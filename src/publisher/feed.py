"""Data feed generation (TZ section 4.2): daily.json + meta.json.

Publication order is atomic: daily.json first, then its SHA-256 in
meta.json. An invalid today slice keeps the last good file, except the
stale-date rule which replaces an outdated file with an explicit
``stale`` day so clients never mistake yesterday for today.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from publisher.errors import PublisherError
from publisher.model import AddressSlice, Event, Profile
from publisher.source import SourceSnapshot
from publisher.telegram_materials import _settlement_display, uk_sort_key
from publisher.timectx import KYIV, RunContext
from publisher.validation import SchemaValidator

DAILY_SCHEMA = "DATA_FEED_DAILY_v1.schema.json"
META_SCHEMA = "DATA_FEED_META_v1.schema.json"
FEED_MATERIAL_KEY = "feed:daily_contract"
STATE_RANK = {"upcoming": 0, "active": 0, "completed": 1, "restored": 1, "canceled": 1}


@dataclass
class FeedBuild:
    """Outcome of one feed build attempt."""

    action: str  # created | edited | unchanged | frozen
    daily: dict[str, Any] | None = None
    daily_bytes: bytes | None = None
    meta_bytes: bytes | None = None
    reason: str | None = None


def serialize_feed(payload: dict[str, Any]) -> bytes:
    """Serialize a feed file: sorted keys, 2-space indent, LF, trailing newline."""
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + "\n").encode("utf-8")


def _day_bounds(target: datetime) -> tuple[datetime, datetime]:
    start = datetime.combine(target.date(), time.min, tzinfo=KYIV)
    return start, start + timedelta(days=1)


def _event_payload(event: Event, target: datetime) -> dict[str, Any]:
    day_start, day_end = _day_bounds(target)
    assert event.starts_at is not None
    start = event.starts_at.astimezone(KYIV)
    start_clipped = max(start, day_start)
    if event.ends_at is None:
        end_time: str | None = None
        time_status = "until_restored"
        ends_after = False
    else:
        end_local = event.ends_at.astimezone(KYIV)
        end_clipped = min(end_local, day_end)
        end_time = "24:00" if end_clipped == day_end else end_clipped.strftime("%H:%M")
        time_status = "scheduled"
        ends_after = end_local > day_end
    streets = sorted({a.street for a in event.addresses if a.street}, key=uk_sort_key)
    return {
        "id": event.event_uid,
        "type": event.kind,
        "state": event.state,
        "start_time": start_clipped.strftime("%H:%M"),
        "end_time": end_time,
        "time_status": time_status,
        "starts_at": start.isoformat(),
        "ends_at": event.ends_at.astimezone(KYIV).isoformat() if event.ends_at else None,
        "starts_before_day": start < day_start,
        "ends_after_day": ends_after,
        "streets": streets,
    }


def _localities(
    slices: dict[str, AddressSlice | None],
    target: datetime,
    profile: Profile | None,
) -> list[dict[str, Any]]:
    by_settlement: dict[str, dict[str, Any]] = {}
    for category in ("emergency", "planned"):
        model = slices.get(category)
        if model is None:
            continue
        for event in model.events:
            sid = event.territory.settlement_id
            display, bare = _settlement_display(profile, sid, event.territory.settlement)
            entry = by_settlement.setdefault(
                sid,
                {
                    "id": sid,
                    "name": display,
                    "type": event.territory.unit_type,
                    "events": [],
                    "_bare": bare,
                    "_sort_events": [],
                },
            )
            payload = _event_payload(event, target)
            entry["_sort_events"].append(
                (
                    STATE_RANK.get(event.state, 2),
                    event.starts_at or target,
                    0 if category == "emergency" else 1,
                    payload,
                )
            )
    localities: list[dict[str, Any]] = []
    for entry in by_settlement.values():
        ordered = sorted(entry["_sort_events"], key=lambda item: item[:3])
        localities.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "type": entry["type"],
                "events": [item[3] for item in ordered],
                "_bare": entry["_bare"],
            }
        )
    localities.sort(
        key=lambda item: (
            0 if item["type"] == "administrative_center" else 1,
            uk_sort_key(str(item["_bare"])),
        )
    )
    for locality in localities:
        locality.pop("_bare", None)
    return localities


def _tomorrow_day(
    *,
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    profile: Profile | None,
    ctx: RunContext,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "date": ctx.tomorrow.isoformat(),
        "label": "tomorrow",
        "status": "waiting",
        "localities": [],
    }
    if ctx.now.hour < 12:
        return base
    results = [
        snapshot.datasets.get("emergency/tomorrow"),
        snapshot.datasets.get("planned/tomorrow"),
    ]
    if any(r is None or r.error is not None or r.status not in {"ok", "waiting"} for r in results):
        base["status"] = "unavailable"
        return base
    if any(r is not None and r.status == "waiting" for r in results):
        return base
    slices = {
        "emergency": address_slices.get("emergency/tomorrow"),
        "planned": address_slices.get("planned/tomorrow"),
    }
    if slices["emergency"] is None or slices["planned"] is None:
        return base
    tomorrow_dt = datetime.combine(ctx.tomorrow, time.min, tzinfo=KYIV)
    base["status"] = "ready"
    base["localities"] = _localities(slices, tomorrow_dt, profile)
    return base


def _today_usable(snapshot: SourceSnapshot) -> bool:
    return all(
        (item := snapshot.datasets.get(key)) is not None and item.usable
        for key in ("emergency/today", "planned/today")
    )


def build_daily(
    *,
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    profile: Profile | None,
    ctx: RunContext,
    existing_daily: dict[str, Any] | None,
    community_id: str = "UA68040390000011141",
    community_name: str = "Старокостянтинівська міська територіальна громада",
    validator: SchemaValidator | None = None,
) -> FeedBuild:
    """Build the next daily.json payload honouring readiness/freeze rules."""
    validator = validator or SchemaValidator()
    tomorrow = _tomorrow_day(
        snapshot=snapshot, address_slices=address_slices, profile=profile, ctx=ctx
    )
    today_dt = datetime.combine(ctx.today, time.min, tzinfo=KYIV)
    if _today_usable(snapshot):
        slices = {
            "emergency": address_slices.get("emergency/today"),
            "planned": address_slices.get("planned/today"),
        }
        today: dict[str, Any] = {
            "date": ctx.today.isoformat(),
            "label": "today",
            "status": "ready",
            "localities": _localities(slices, today_dt, profile),
        }
        top_status = "ok"
    else:
        existing_date = None
        if existing_daily:
            days = existing_daily.get("days")
            if isinstance(days, list) and days and isinstance(days[0], dict):
                existing_date = days[0].get("date")
        if existing_daily is None or existing_date == ctx.today.isoformat():
            return FeedBuild(
                action="frozen",
                reason="today_invalid_keep_existing"
                if existing_daily
                else "today_invalid_no_existing",
            )
        today = {
            "date": ctx.today.isoformat(),
            "label": "today",
            "status": "stale",
            "localities": [],
        }
        top_status = "stale"

    candidate: dict[str, Any] = {
        "schema_version": 1,
        "kind": "svitlosk.daily",
        "status": top_status,
        "updated_at": ctx.now.isoformat(),
        "timezone": "Europe/Kyiv",
        "community": {"id": community_id, "name": community_name},
        "days": [today, tomorrow],
    }

    if existing_daily is not None:
        existing_cmp = copy.deepcopy(existing_daily)
        candidate_cmp = copy.deepcopy(candidate)
        existing_cmp.pop("updated_at", None)
        candidate_cmp.pop("updated_at", None)
        if existing_cmp == candidate_cmp:
            return FeedBuild(action="unchanged", daily=existing_daily, reason="payload_unchanged")

    daily_errors = validator.validate_own(DAILY_SCHEMA, candidate)
    if daily_errors:
        raise PublisherError(f"daily schema: {daily_errors[0]}")
    daily_bytes = serialize_feed(candidate)
    meta: dict[str, Any] = {
        "version": 1,
        "updated_at": candidate["updated_at"],
        "dates": [ctx.today.isoformat(), ctx.tomorrow.isoformat()],
        "sha256": hashlib.sha256(daily_bytes).hexdigest(),
    }
    meta_errors = validator.validate_own(META_SCHEMA, meta)
    if meta_errors:
        raise PublisherError(f"meta schema: {meta_errors[0]}")
    return FeedBuild(
        action="created" if existing_daily is None else "edited",
        daily=candidate,
        daily_bytes=daily_bytes,
        meta_bytes=serialize_feed(meta),
    )


def read_existing_daily(feed_dir: Path) -> dict[str, Any] | None:
    """Read the currently published daily.json, if any."""
    path = feed_dir / "data" / "daily.json"
    if not path.exists():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublisherError(f"existing daily.json unreadable: {exc}") from exc
    if not isinstance(loaded, dict):
        raise PublisherError("existing daily.json is not an object")
    return loaded


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def write_feed(feed_dir: Path, build: FeedBuild) -> None:
    """Publish daily.json then meta.json atomically (meta only after daily)."""
    if build.daily_bytes is None or build.meta_bytes is None:
        return
    data_dir = feed_dir / "data"
    _atomic_write(data_dir / "daily.json", build.daily_bytes)
    _atomic_write(data_dir / "meta.json", build.meta_bytes)
