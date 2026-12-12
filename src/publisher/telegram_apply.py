"""Apply desired Telegram text materials against stored state (TZ 4.1, 6.4).

Rules implemented here: edit in place when the hash changed (never resend
blindly), one successor post when an edit is definitively refused, record
``unknown_outcome`` when a creation outcome is uncertain, and turn today's
emptied city/okrug posts into the short "no outages" text instead of
deleting them. Photo materials are step 3 and are untouched here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from publisher.errors import PublisherError
from publisher.model import Profile
from publisher.state import StateData
from publisher.telegram_client import (
    TelegramApiError,
    TelegramTextClient,
    TelegramUnknownOutcome,
)
from publisher.telegram_materials import DesiredMaterial, content_hash, esc
from publisher.timectx import RunContext

TEXT_ROLES = frozenset({"summary", "city", "okrug", "monitor_status"})


@dataclass
class ApplyOutcome:
    """Counters and problem lists for one Telegram apply pass."""

    created: int = 0
    edited: int = 0
    deleted: int = 0
    skipped: int = 0
    frozen: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)

    def telegram_counters(self) -> dict[str, int]:
        return {
            "created": self.created,
            "edited": self.edited,
            "deleted": self.deleted,
            "skipped": self.skipped,
        }


def _materials(state: StateData) -> list[dict[str, Any]]:
    materials = state.get("materials")
    if not isinstance(materials, list):
        raise PublisherError("state materials is not a list")
    return [m for m in materials if isinstance(m, dict)]


def _find(state: StateData, key: str) -> dict[str, Any] | None:
    for material in _materials(state):
        if material.get("material_key") == key:
            return material
    return None


def _upsert(state: StateData, record: dict[str, Any]) -> dict[str, Any]:
    existing = _find(state, str(record["material_key"]))
    if existing is None:
        materials = state.setdefault("materials", [])
        assert isinstance(materials, list)
        materials.append(record)
        return record
    existing.update(record)
    return existing


def _base_record(
    desired: DesiredMaterial, ctx: RunContext, *, remote_id: str | None
) -> dict[str, Any]:
    return {
        "material_key": desired.material_key,
        "channel": "telegram",
        "target_date": desired.target_date,
        "role": desired.role,
        "part": desired.part,
        "remote_id": remote_id,
        "content_hash": desired.sha256,
        "last_text": desired.text,
        "source_datasets": list(desired.source_datasets),
        "event_uids": list(desired.event_uids),
        "op_state": "active",
        "first_published_at": ctx.now.isoformat() if remote_id else None,
        "last_edited_at": ctx.now.isoformat() if remote_id else None,
        "last_error": None,
        "cleanup_attempts": 0,
    }


def _publish_text(desired: DesiredMaterial, ctx: RunContext, text: str) -> str:
    """Append the update timestamp shown to readers (hash stays base-based)."""
    del desired
    return f"{text}\nОновлено: {ctx.now.strftime('%H:%M')}"


def _empty_text_for(record: dict[str, Any], ctx: RunContext, profile: Profile | None) -> str | None:
    """Short 'no outages' replacement for an emptied city/okrug post."""
    key = str(record.get("material_key", ""))
    parts = key.split(":")
    title: str | None = None
    if record.get("role") == "city" and len(parts) >= 5:
        title = "м. Старокостянтинів"
    elif record.get("role") == "okrug" and len(parts) >= 5:
        okrug_id = parts[4]
        if profile is not None:
            for info in profile.settlements.values():
                if info.okrug_id == okrug_id and info.okrug_name:
                    title = f"{info.okrug_name} старостинський округ"
                    break
        if title is None:
            title = okrug_id.removeprefix("name-")
    if title is None:
        return None
    stamp = ctx.now.strftime("%H:%M")
    return f"<b>{esc(title)}</b>\n\nСтаном на {stamp} знеструмлень немає."


def apply_telegram_texts(
    *,
    desired: list[DesiredMaterial],
    state: StateData,
    client: TelegramTextClient | None,
    ctx: RunContext,
    profile: Profile | None = None,
    dry_run: bool = False,
) -> ApplyOutcome:
    """Create/edit text posts to match ``desired``; mutates ``state`` unless dry-run."""
    outcome = ApplyOutcome()
    if not dry_run and client is None:
        raise PublisherError("telegram client required when not dry-run")

    desired_keys = {d.material_key for d in desired}

    for item in desired:
        record = _find(state, item.material_key)
        op_state = record.get("op_state") if record else None
        if op_state == "unknown_outcome":
            outcome.skipped += 1
            outcome.unknown.append(item.material_key)
            continue
        remote_id = record.get("remote_id") if record else None
        stored_hash = record.get("content_hash") if record else None
        needs_create = remote_id is None
        needs_edit = not needs_create and stored_hash != item.sha256

        if not needs_create and not needs_edit:
            outcome.skipped += 1
            continue
        if dry_run:
            if needs_create:
                outcome.created += 1
            else:
                outcome.edited += 1
            continue
        assert client is not None
        published_text = _publish_text(item, ctx, item.text)
        if needs_create:
            _create(item, state, client, ctx, published_text, outcome, record)
        else:
            _edit(item, state, client, ctx, published_text, outcome, record, str(remote_id))

    _handle_orphans(desired_keys, state, client, ctx, profile, outcome, dry_run)
    return outcome


def _create(
    item: DesiredMaterial,
    state: StateData,
    client: TelegramTextClient,
    ctx: RunContext,
    text: str,
    outcome: ApplyOutcome,
    record: dict[str, Any] | None,
) -> None:
    try:
        remote_id = client.send_message(text)
    except TelegramUnknownOutcome as exc:
        new_record = _base_record(item, ctx, remote_id=None)
        new_record.update({"op_state": "unknown_outcome", "last_error": str(exc)[:300]})
        _upsert(state, new_record)
        outcome.unknown.append(item.material_key)
        outcome.skipped += 1
        return
    except TelegramApiError as exc:
        new_record = _base_record(item, ctx, remote_id=None)
        new_record.update({"op_state": "frozen", "last_error": str(exc)[:300]})
        _upsert(state, new_record)
        outcome.frozen.append(item.material_key)
        outcome.skipped += 1
        return
    new_record = _base_record(item, ctx, remote_id=remote_id)
    if record is not None:
        new_record["first_published_at"] = record.get("first_published_at")
        previous = record.get("previous_ids")
        new_record["previous_ids"] = previous if isinstance(previous, list) else []
    _upsert(state, new_record)
    outcome.created += 1


def _edit(
    item: DesiredMaterial,
    state: StateData,
    client: TelegramTextClient,
    ctx: RunContext,
    text: str,
    outcome: ApplyOutcome,
    record: dict[str, Any] | None,
    remote_id: str,
) -> None:
    assert record is not None
    try:
        client.edit_message(remote_id, text)
    except TelegramUnknownOutcome as exc:  # defensive: edits are idempotent in client
        record.update({"op_state": "unknown_outcome", "last_error": str(exc)[:300]})
        outcome.unknown.append(item.material_key)
        outcome.skipped += 1
        return
    except (TelegramApiError, PublisherError) as exc:
        _successor(item, state, client, ctx, text, outcome, record, remote_id, exc)
        return
    record.update(
        {
            "content_hash": item.sha256,
            "last_text": item.text,
            "source_datasets": list(item.source_datasets),
            "event_uids": list(item.event_uids),
            "last_edited_at": ctx.now.isoformat(),
            "op_state": "active",
            "last_error": None,
        }
    )
    outcome.edited += 1


def _successor(
    item: DesiredMaterial,
    state: StateData,
    client: TelegramTextClient,
    ctx: RunContext,
    text: str,
    outcome: ApplyOutcome,
    record: dict[str, Any],
    old_remote_id: str,
    cause: PublisherError,
) -> None:
    successor_text = f"<b>ОНОВЛЕНО</b>\n{text}"
    try:
        new_remote_id = client.send_message(successor_text)
    except TelegramUnknownOutcome as exc:
        record.update({"op_state": "unknown_outcome", "last_error": str(exc)[:300]})
        outcome.unknown.append(item.material_key)
        outcome.skipped += 1
        return
    except TelegramApiError as exc:
        record.update({"op_state": "frozen", "last_error": str(exc)[:300]})
        outcome.frozen.append(item.material_key)
        outcome.skipped += 1
        return
    previous = record.get("previous_ids")
    previous_ids = previous if isinstance(previous, list) else []
    previous_ids.append(old_remote_id)
    record.update(
        {
            "remote_id": new_remote_id,
            "successor_id": new_remote_id,
            "previous_ids": previous_ids,
            "content_hash": item.sha256,
            "last_text": item.text,
            "source_datasets": list(item.source_datasets),
            "event_uids": list(item.event_uids),
            "last_edited_at": ctx.now.isoformat(),
            "op_state": "active",
            "last_error": f"edit failed ({cause}); successor created",
        }
    )
    outcome.edited += 1


def _handle_orphans(
    desired_keys: set[str],
    state: StateData,
    client: TelegramTextClient | None,
    ctx: RunContext,
    profile: Profile | None,
    outcome: ApplyOutcome,
    dry_run: bool,
) -> None:
    for record in list(_materials(state)):
        if record.get("channel") != "telegram" or record.get("role") not in TEXT_ROLES:
            continue
        key = str(record.get("material_key", ""))
        if key in desired_keys or record.get("op_state") == "unknown_outcome":
            continue
        if record.get("op_reason") == "day archived":
            continue
        if record.get("role") == "monitor_status":
            continue
        target = record.get("target_date")
        if target != ctx.today.isoformat():
            # Yesterday's or tomorrow's missing posts freeze until their own
            # handling (rollover / forecast gate); photo roles untouched here.
            outcome.frozen.append(key)
            outcome.skipped += 1
            continue
        if record.get("role") not in {"city", "okrug"}:
            outcome.frozen.append(key)
            outcome.skipped += 1
            continue
        empty_text = _empty_text_for(record, ctx, profile)
        remote_id = record.get("remote_id")
        if empty_text is None or not isinstance(remote_id, str):
            outcome.frozen.append(key)
            outcome.skipped += 1
            continue
        empty_hash = content_hash(empty_text)
        if record.get("content_hash") == empty_hash:
            outcome.skipped += 1
            continue
        if dry_run:
            outcome.edited += 1
            continue
        assert client is not None
        try:
            client.edit_message(remote_id, empty_text)
        except TelegramUnknownOutcome as exc:
            record.update({"op_state": "unknown_outcome", "last_error": str(exc)[:300]})
            outcome.unknown.append(key)
            outcome.skipped += 1
            continue
        except PublisherError as exc:
            record.update({"op_state": "frozen", "last_error": str(exc)[:300]})
            outcome.frozen.append(key)
            outcome.skipped += 1
            continue
        record.update(
            {
                "content_hash": empty_hash,
                "event_uids": [],
                "last_edited_at": ctx.now.isoformat(),
                "last_error": None,
            }
        )
        outcome.edited += 1


def close_yesterday(
    *,
    state: StateData,
    client: TelegramTextClient | None,
    ctx: RunContext,
    dry_run: bool = False,
) -> ApplyOutcome:
    """Day rollover for text posts: restore yesterday's full journal texts.

    Posts shortened to the "no outages" text during yesterday are edited
    back to their last full text (position in the channel is preserved),
    then marked archived (``op_state=frozen``, ``op_reason="day archived"``)
    and never touched again. State records older than yesterday are purged
    from memory only; the posts themselves stay in the channel forever.
    No successor posts are created here: a failed restore edit freezes the
    record for the next run instead of moving history to the channel end.
    """
    outcome = ApplyOutcome()
    if not dry_run and client is None:
        raise PublisherError("telegram client required when not dry-run")
    yesterday_iso = date.fromordinal(ctx.today.toordinal() - 1).isoformat()
    records = _materials(state)

    # Purge state records older than yesterday (posts in channel untouched).
    materials = state.get("materials")
    if isinstance(materials, list) and not dry_run:
        state["materials"] = [
            m
            for m in materials
            if not (
                isinstance(m, dict)
                and m.get("channel") == "telegram"
                and m.get("role") in TEXT_ROLES
                and isinstance(m.get("target_date"), str)
                and m["target_date"] < yesterday_iso
            )
        ]
        records = _materials(state)

    for record in records:
        if record.get("channel") != "telegram" or record.get("role") not in TEXT_ROLES:
            continue
        if record.get("target_date") != yesterday_iso or record.get("role") == "monitor_status":
            continue
        key = str(record.get("material_key", ""))
        if record.get("op_state") == "unknown_outcome":
            outcome.unknown.append(key)
            outcome.skipped += 1
            continue
        last_text = record.get("last_text")
        remote_id = record.get("remote_id")
        if not isinstance(last_text, str) or not isinstance(remote_id, str):
            # Nothing to restore (never had a full version); freeze as history.
            if not dry_run:
                record.update({"op_state": "frozen", "op_reason": "day archived"})
            outcome.skipped += 1
            continue
        final_hash = content_hash(last_text)
        if record.get("content_hash") == final_hash:
            if not dry_run:
                record.update({"op_state": "frozen", "op_reason": "day archived"})
            outcome.skipped += 1
            continue
        if dry_run:
            outcome.edited += 1
            continue
        assert client is not None
        final_text = f"{last_text}\nОновлено: {ctx.now.strftime('%H:%M')}"
        try:
            client.edit_message(remote_id, final_text)
        except TelegramUnknownOutcome as exc:
            record.update({"op_state": "unknown_outcome", "last_error": str(exc)[:300]})
            outcome.unknown.append(key)
            outcome.skipped += 1
            continue
        except PublisherError as exc:
            record.update({"op_state": "frozen", "last_error": str(exc)[:300]})
            outcome.frozen.append(key)
            outcome.skipped += 1
            continue
        record.update(
            {
                "content_hash": final_hash,
                "last_edited_at": ctx.now.isoformat(),
                "op_state": "frozen",
                "op_reason": "day archived",
                "last_error": None,
            }
        )
        outcome.edited += 1
    return outcome
