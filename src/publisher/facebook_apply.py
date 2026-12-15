"""Facebook planner: apply desired posts to state (TZ sections 4.3, 6.4).

Creations are upload-unpublished-photos then create the post; on an
unknown outcome the material is recorded ``unknown_outcome`` and
never blindly resent. Text-only changes edit the post in place;
image changes replace transactionally (new post, confirm, delete old).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from publisher.facebook_client import (
    FacebookApiError,
    FacebookClient,
    FacebookUnknownOutcome,
)
from publisher.facebook_materials import DesiredFacebook
from publisher.timectx import RunContext, iso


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


def _fresh_record(desired: DesiredFacebook, ctx: RunContext) -> dict[str, Any]:
    return {
        "material_key": desired.material_key,
        "channel": "facebook",
        "target_date": desired.target_date.isoformat(),
        "role": desired.role,
        "part": None,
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
            outcome.frozen.append(key)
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
                outcome.warnings.append(key)
        _store_success(record, desired, ctx, post_id, photo_ids, previous_ids=previous_ids)
        outcome.edited += 1
        outcome.created_keys.append(key)

    return outcome
