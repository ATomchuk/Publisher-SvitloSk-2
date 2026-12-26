"""Facebook planner: apply desired posts to state (TZ sections 4.3, 6.4).

Creations are upload-unpublished-photos then create the post; on an
unknown outcome the material is recorded ``unknown_outcome`` and
never blindly resent. Text-only changes edit the post in place;
image changes replace transactionally (new post, confirm, delete old).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

import requests

from publisher.daylog import events_for_date
from publisher.facebook_client import (
    FacebookApiError,
    FacebookClient,
    FacebookUnknownOutcome,
)
from publisher.facebook_materials import (
    DesiredFacebook,
    build_facebook_history_parts,
)
from publisher.model import Profile
from publisher.timectx import RunContext, iso, parse_dt


@dataclass
class FacebookOutcome:
    """Counters and problem lists for one Facebook apply pass."""

    created: int = 0
    edited: int = 0
    deleted: int = 0
    skipped: int = 0
    created_keys: list[str] = field(default_factory=list)
    frozen: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def counters(self) -> dict[str, int]:
        return {
            "created": self.created,
            "edited": self.edited,
            "deleted": self.deleted,
            "skipped": self.skipped,
        }


def _images_digest(image_hashes: tuple[str, ...]) -> str:
    """Digest of image hashes, persisted in the record's caption_hash field."""
    digest = hashlib.sha256()
    for image_hash in image_hashes:
        digest.update(image_hash.encode("ascii"))
        digest.update(b"\0")
    return digest.hexdigest()


def _find_record(state: dict[str, Any], key: str) -> dict[str, Any] | None:
    for record in state.get("materials", []):
        if isinstance(record, dict) and record.get("material_key") == key:
            return record
    return None


def _base_key(key: str) -> str:
    base, separator, suffix = key.rpartition(":part")
    return base if separator and suffix.isdigit() else key


def _part_index(key: str, base: str) -> int | None:
    if key == base:
        return 1
    prefix = f"{base}:part"
    if key.startswith(prefix):
        suffix = key[len(prefix) :]
        if suffix.isdigit():
            return int(suffix)
    return None


def _fresh_record(desired: DesiredFacebook, ctx: RunContext) -> dict[str, Any]:
    return {
        "material_key": desired.material_key,
        "channel": "facebook",
        "target_date": desired.target_date.isoformat(),
        "role": desired.role,
        "part": desired.part,
        "channel_id": None,
        "remote_id": None,
        "remote_ids": None,
        "successor_id": None,
        "previous_ids": [],
        "content_hash": desired.content_hash,
        "caption_hash": _images_digest(desired.image_hashes),
        "source_datasets": list(desired.source_datasets),
        "event_uids": [],
        "first_published_at": None,
        "last_edited_at": None,
        "design_version": desired.design_version or None,
        "render_created_at": ctx.now.strftime("%d.%m.%Y, %H:%M"),
        "op_state": "active",
        "op_reason": None,
        "cleanup_attempts": 0,
        "last_error": None,
        "last_text": desired.message,
    }


def _store_success(
    record: dict[str, Any],
    desired: DesiredFacebook,
    ctx: RunContext,
    post_id: str,
    photo_ids: list[str],
    *,
    previous_ids: list[str],
) -> None:
    now_iso = iso(ctx.now)
    record["remote_id"] = post_id
    record["remote_ids"] = photo_ids
    record["previous_ids"] = previous_ids
    record["content_hash"] = desired.content_hash
    record["caption_hash"] = _images_digest(desired.image_hashes)
    record["part"] = desired.part
    record["op_state"] = "active"
    record["op_reason"] = None
    record["last_error"] = None
    record["last_text"] = desired.message
    record["last_edited_at"] = now_iso
    if not record.get("first_published_at"):
        record["first_published_at"] = now_iso


def _create_post(
    desired: DesiredFacebook,
    client: FacebookClient,
    record: dict[str, Any],
    outcome: FacebookOutcome,
) -> tuple[str, list[str]] | None:
    """Upload unpublished photos and create the post; None on failure."""
    uploaded: list[str] = []
    try:
        for image in desired.images:
            uploaded.append(client.upload_unpublished_photo(image))
        return client.create_post(desired.message, uploaded), uploaded
    except FacebookUnknownOutcome:
        record["op_state"] = "unknown_outcome"
        record["remote_ids"] = uploaded or None
        record["last_error"] = "create outcome unknown"
        outcome.unknown.append(desired.material_key)
        return None
    except FacebookApiError as exc:
        record["op_state"] = "frozen"
        record["last_error"] = f"facebook {exc.error_code}"
        outcome.frozen.append(desired.material_key)
        return None
    except requests.RequestException as exc:
        record["op_state"] = "frozen"
        record["last_error"] = f"facebook transport: {exc.__class__.__name__}"
        outcome.frozen.append(desired.material_key)
        return None


def apply_facebook(
    *,
    desireds: list[DesiredFacebook],
    state: dict[str, Any],
    client: FacebookClient | None,
    ctx: RunContext,
    dry_run: bool,
) -> FacebookOutcome:
    """Create/edit/replace Facebook posts to match desired materials."""
    outcome = FacebookOutcome()
    materials = state.setdefault("materials", [])

    for desired in desireds:
        key = desired.material_key
        record = _find_record(state, key)

        if record is not None and record.get("op_state") == "unknown_outcome":
            # Terminal until manual reconciliation, exactly like Telegram:
            # never resend blindly and never report it as a data freeze.
            outcome.unknown.append(key)
            outcome.skipped += 1
            continue

        # Unchanged content hash (message and images) on an active record: no-op.
        if (
            record is not None
            and record.get("content_hash") == desired.content_hash
            and record.get("last_text") == desired.message
            and record.get("op_state") == "active"
        ):
            outcome.skipped += 1
            continue

        if dry_run:
            if record is None or record.get("content_hash") != desired.content_hash:
                outcome.created += 1
                outcome.created_keys.append(key)
            else:
                outcome.skipped += 1
            continue

        assert client is not None

        if record is None:
            record = _fresh_record(desired, ctx)
            materials.append(record)
            created_post = _create_post(desired, client, record, outcome)
            if created_post is not None:
                post_id, photo_ids = created_post
                _store_success(record, desired, ctx, post_id, photo_ids, previous_ids=[])
                outcome.created += 1
                outcome.created_keys.append(key)
            continue

        # Existing record. Same images + new message: edit in place.
        same_images = record.get("caption_hash") == _images_digest(desired.image_hashes)
        text_changed = record.get("last_text") != desired.message
        if same_images and text_changed and record.get("remote_id"):
            try:
                client.edit_post(str(record["remote_id"]), desired.message)
            except FacebookApiError:
                pass  # fall through to transactional replacement
            else:
                record["content_hash"] = desired.content_hash
                record["caption_hash"] = _images_digest(desired.image_hashes)
                record["last_text"] = desired.message
                record["last_edited_at"] = iso(ctx.now)
                record["last_error"] = None
                outcome.edited += 1
                continue

        # Transactional replacement: new post first, then delete the old.
        old_post_id = record.get("remote_id")
        previous_ids = list(record.get("previous_ids") or [])
        created_post = _create_post(desired, client, record, outcome)
        if created_post is None:
            continue
        post_id, photo_ids = created_post
        if isinstance(old_post_id, str) and old_post_id:
            previous_ids.append(old_post_id)
            try:
                client.delete_post(old_post_id)
                outcome.deleted += 1
            except FacebookApiError:
                # The new post is live; the old one must be retried (ADR-0004).
                record["op_state"] = "cleanup_pending"
                record["previous_ids"] = previous_ids
                record["last_error"] = "old post delete failed"
                outcome.frozen.append(key)
        _store_success(record, desired, ctx, post_id, photo_ids, previous_ids=previous_ids)
        outcome.edited += 1
        outcome.created_keys.append(key)

    # A post that used to need a continuation but no longer does must not leave
    # the old continuation post in the feed.  Only parts whose base post is
    # still desired are removed here, so a frozen material is never touched.
    desired_keys = {desired.material_key for desired in desireds}
    desired_bases = {_base_key(key) for key in desired_keys}
    for record in list(materials):
        if not isinstance(record, dict) or record.get("channel") != "facebook":
            continue
        key = str(record.get("material_key", ""))
        base = _base_key(key)
        if key == base or base not in desired_bases or key in desired_keys:
            continue
        if record.get("op_state") == "unknown_outcome":
            outcome.unknown.append(key)
            outcome.skipped += 1
            continue
        remote_id = record.get("remote_id")
        if dry_run:
            if isinstance(remote_id, str):
                outcome.deleted += 1
            continue
        if not isinstance(remote_id, str) or client is None:
            materials.remove(record)
            continue
        try:
            client.delete_post(remote_id)
        except FacebookApiError as exc:
            record["last_error"] = f"facebook {exc.error_code}"
            outcome.frozen.append(key)
            continue
        materials.remove(record)
        outcome.deleted += 1

    return outcome


def retry_pending_cleanup(
    *,
    state: dict[str, Any],
    client: FacebookClient,
    outcome: FacebookOutcome,
    max_attempts: int = 3,
) -> None:
    """Retry deleting superseded Facebook posts recorded as cleanup_pending."""
    for record in list(state.get("materials", [])):
        if not isinstance(record, dict) or record.get("channel") != "facebook":
            continue
        if record.get("op_state") != "cleanup_pending":
            continue
        key = str(record.get("material_key", ""))
        pending = [
            str(post_id)
            for post_id in (record.get("previous_ids") or [])
            if isinstance(post_id, str)
        ]
        remaining: list[str] = []
        for post_id in pending:
            try:
                client.delete_post(post_id)
                outcome.deleted += 1
            except FacebookApiError:
                remaining.append(post_id)
        record["previous_ids"] = remaining
        attempts = int(record.get("cleanup_attempts") or 0) + 1
        record["cleanup_attempts"] = attempts
        if remaining and attempts >= max_attempts:
            record["op_state"] = "abandoned"
            record["last_error"] = "old post delete failed repeatedly"
            outcome.warnings.append(key)
        elif not remaining:
            record["op_state"] = "active"
            record["last_error"] = None


def finalize_day_facebook(
    *,
    state: dict[str, Any],
    client: FacebookClient | None,
    ctx: RunContext,
    profile: Profile | None = None,
    months: tuple[str, ...] | None = None,
    dry_run: bool = False,
) -> FacebookOutcome | None:
    """Finalize yesterday's Facebook day post from the day log (ADR-0004).

    Returns ``None`` when the log does not cover the closed day (migration) so
    the post keeps its last content, exactly like the Telegram fallback. An
    empty day covered by the log is closed too: the short-text day post is
    already final, so only the day's records are archived.
    """
    yesterday = date.fromordinal(ctx.today.toordinal() - 1)
    yesterday_iso = yesterday.isoformat()
    started_raw = state.get("day_log_started_at")
    started = parse_dt(started_raw) if isinstance(started_raw, str) else None
    midnight = datetime.combine(yesterday, time.min, tzinfo=ctx.now.tzinfo)
    if started is None or started >= midnight:
        return None
    outcome = FacebookOutcome()
    if not dry_run and client is None:
        return outcome
    grouped = events_for_date(state, yesterday_iso)
    if not any(grouped.values()):
        if not dry_run:
            _archive_facebook_day_records(state, yesterday_iso, roles=frozenset({"cover", "gpv"}))
        return outcome
    parts = build_facebook_history_parts(
        events=grouped, profile=profile, target=yesterday, months=months
    )
    base_key = f"facebook:cover_post:{yesterday_iso}"
    if not parts:
        outcome.frozen.append(base_key)
        return outcome
    wanted = {index: message for index, message in enumerate(parts, start=1)}
    existing: dict[int, dict[str, Any]] = {}
    for material in state.get("materials", []):
        if not isinstance(material, dict) or material.get("channel") != "facebook":
            continue
        if material.get("role") != "cover" or material.get("target_date") != yesterday_iso:
            continue
        index = _part_index(str(material.get("material_key", "")), base_key)
        if index is not None:
            existing[index] = material

    for index, message in wanted.items():
        key = base_key if index == 1 else f"{base_key}:part{index}"
        record = existing.get(index)
        if record is None:
            if index == 1:
                continue  # no live day post to finalize (legacy state)
            if dry_run:
                outcome.created += 1
                continue
            assert client is not None
            desired = DesiredFacebook(
                material_key=key,
                role="cover",
                target_date=yesterday,
                message=message,
                images=(),
                image_hashes=(),
                content_hash=hashlib.sha256(message.encode("utf-8")).hexdigest(),
                source_datasets=(),
                design_version="",
                part=index,
            )
            record = _fresh_record(desired, ctx)
            materials = state.setdefault("materials", [])
            materials.append(record)
            created_post = _create_post(desired, client, record, outcome)
            if created_post is not None:
                post_id, photo_ids = created_post
                _store_success(record, desired, ctx, post_id, photo_ids, previous_ids=[])
                record.update(
                    {"op_state": "archived", "op_reason": "day closed", "last_error": None}
                )
                outcome.created += 1
            continue
        if record.get("op_state") == "unknown_outcome":
            outcome.unknown.append(key)
            outcome.skipped += 1
        elif record.get("last_text") == message:
            if not dry_run:
                record.update(
                    {"op_state": "archived", "op_reason": "day closed", "last_error": None}
                )
            outcome.skipped += 1
        elif dry_run:
            outcome.edited += 1
        elif isinstance(record.get("remote_id"), str):
            try:
                client.edit_post(str(record["remote_id"]), message)  # type: ignore[union-attr]
            except FacebookUnknownOutcome as exc:
                record.update({"op_state": "unknown_outcome", "last_error": str(exc)[:300]})
                outcome.unknown.append(key)
            except FacebookApiError as exc:
                record.update({"op_state": "frozen", "last_error": f"facebook {exc.error_code}"})
                outcome.frozen.append(key)
            else:
                record.update(
                    {
                        "last_text": message,
                        "last_edited_at": iso(ctx.now),
                        "op_state": "archived",
                        "op_reason": "day closed",
                        "last_error": None,
                    }
                )
                outcome.edited += 1
        else:
            outcome.frozen.append(key)
            outcome.skipped += 1

    # Parts that were needed while the day was live but are no longer needed
    # in the finalized text are removed, never left in the feed as orphans.
    for index, record in existing.items():
        if index in wanted:
            continue
        key = str(record.get("material_key", ""))
        if record.get("op_state") == "unknown_outcome":
            outcome.unknown.append(key)
            outcome.skipped += 1
            continue
        remote_id = record.get("remote_id")
        if dry_run:
            if isinstance(remote_id, str):
                outcome.deleted += 1
            continue
        if isinstance(remote_id, str):
            try:
                client.delete_post(remote_id)  # type: ignore[union-attr]
            except FacebookApiError as exc:
                record.update(
                    {
                        "op_state": "cleanup_pending",
                        "last_error": f"facebook {exc.error_code}",
                    }
                )
                outcome.frozen.append(key)
                continue
            outcome.deleted += 1
        materials_list = state.get("materials")
        if isinstance(materials_list, list) and record in materials_list:
            materials_list.remove(record)

    # The closed day's carousel becomes history as well.
    if not dry_run:
        _archive_facebook_day_records(state, yesterday_iso, roles=frozenset({"gpv"}))
    return outcome


def _archive_facebook_day_records(
    state: dict[str, Any],
    yesterday_iso: str,
    *,
    roles: frozenset[str],
) -> None:
    """Mark closed-day records of the given roles as archived history."""
    for material in state.get("materials", []):
        if not isinstance(material, dict) or material.get("channel") != "facebook":
            continue
        if material.get("target_date") != yesterday_iso:
            continue
        if material.get("role") not in roles:
            continue
        if material.get("op_state") == "unknown_outcome":
            continue
        material.update({"op_state": "archived", "op_reason": "day closed", "last_error": None})
