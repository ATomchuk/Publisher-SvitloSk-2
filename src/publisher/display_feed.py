"""Display channel generation (display 1.0 contract: today.json, tomorrow.json).

Publishes two lightweight JSON files under ``data/display/`` on the ``feed``
branch for direct consumption by the 3-row outage display (``3strichkiDisplej``
v0.5). Only verified ``active`` and ``upcoming`` emergency/planned outages are
included (no completed/restored/canceled entries, no house numbers), grouped in
canonical community order: administrative center, then okrugs in Ukrainian
alphabetical order.

Unlike the social channels and ``daily.json``, ``tomorrow.json`` has no 12:00
gate: valid tomorrow data is exposed immediately once verified from the parser.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from publisher.errors import PublisherError
from publisher.feed import _atomic_write, serialize_feed
from publisher.messages import msg
from publisher.model import AddressSlice, Event, Profile, SubqueueTree
from publisher.source import SourceSnapshot
from publisher.telegram_materials import _settlement_display, uk_sort_key
from publisher.timectx import KYIV, RunContext, parse_dt
from publisher.validation import SchemaValidator

DISPLAY_SCHEMA = "DISPLAY_OUTAGES_v1.schema.json"
DISPLAY_TODAY_KEY = "feed:display_today"
DISPLAY_TOMORROW_KEY = "feed:display_tomorrow"
DISPLAY_SLICES: tuple[str, ...] = ("today", "tomorrow")
ACTIVE_EVENT_STATES = frozenset({"active", "upcoming"})
UNCERTAIN_ADDRESS_STATUSES = frozenset({"unverified_street", "ambiguous_range"})
ALLOWED_CHANGE_TYPES = frozenset(
    {
        "added",
        "time_changed",
        "addresses_changed",
        "state_changed",
        "restored",
        "canceled",
        "rescheduled",
    }
)


@dataclass
class DisplaySliceBuild:
    """Outcome of building one display slice file (today or tomorrow)."""

    slice_name: str
    action: str  # created | edited | unchanged | frozen
    payload: dict[str, Any] | None = None
    payload_bytes: bytes | None = None
    reason: str | None = None


@dataclass
class DisplayBuild:
    """Combined outcome for both display channel slices."""

    today: DisplaySliceBuild
    tomorrow: DisplaySliceBuild


def _zero_counts() -> dict[str, int]:
    return {
        "total_events": 0,
        "emergency_active": 0,
        "planned_active": 0,
        "upcoming": 0,
        "completed": 0,
        "settlements": 0,
        "houses": 0,
    }


def _display_path(feed_dir: Path, slice_name: str) -> Path:
    return feed_dir / "data" / "display" / f"{slice_name}.json"


def read_existing_display(feed_dir: Path, slice_name: str) -> dict[str, Any] | None:
    """Read the currently published display slice JSON, if present."""
    path = _display_path(feed_dir, slice_name)
    if not path.exists():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublisherError(f"existing display/{slice_name}.json unreadable: {exc}") from exc
    if not isinstance(loaded, dict):
        raise PublisherError(f"existing display/{slice_name}.json is not an object")
    return loaded


def _event_change_meta(event: Event) -> tuple[str, str | None]:
    assert event.starts_at is not None
    fallback_at = event.starts_at.astimezone(KYIV).isoformat()
    latest_dt: datetime | None = None
    latest_at = fallback_at
    latest_type: str | None = None
    for item in event.changes:
        if not isinstance(item, dict):
            continue
        raw_at = item.get("at")
        parsed = parse_dt(raw_at) if isinstance(raw_at, str) else None
        if parsed is None:
            continue
        if latest_dt is None or parsed >= latest_dt:
            latest_dt = parsed
            latest_at = parsed.astimezone(KYIV).isoformat()
            raw_type = item.get("type")
            latest_type = raw_type if raw_type in ALLOWED_CHANGE_TYPES else None
    return latest_at, latest_type


def _street_items(
    event: Event,
    subqueue_tree: SubqueueTree | None = None,
) -> list[dict[str, Any]]:
    by_street: dict[str, tuple[set[str], bool]] = {}
    for address in event.addresses:
        street = address.street.strip()
        if not street:
            continue
        houses, uncertain = by_street.get(street, (set(), False))
        if address.address_status in UNCERTAIN_ADDRESS_STATUSES:
            uncertain = True
        for house in address.houses:
            cleaned = house.strip()
            if cleaned:
                houses.add(cleaned)
        by_street[street] = (houses, uncertain)
    rows: list[tuple[str, int, bool | None, int | None]] = []
    for street, (houses, uncertain) in by_street.items():
        reg_houses = (
            subqueue_tree.houses_for(event.territory.settlement_id, street)
            if subqueue_tree is not None
            else None
        )
        if not reg_houses:
            total_houses: int | None = None
            partial: bool | None = None
        else:
            total_houses = len(reg_houses)
            if uncertain or not houses:
                partial = None
            elif reg_houses <= houses:
                partial = False
            else:
                partial = True
        rows.append((street, len(houses), partial, total_houses))
    rows.sort(key=lambda row: (-row[1], uk_sort_key(row[0])))
    return [
        {
            "name": street,
            "houses_count": count,
            "partial": partial,
            "total_houses": total_houses,
        }
        for street, count, partial, total_houses in rows
    ]


def _sources_checked_at(snapshot: SourceSnapshot, slice_name: str) -> dict[str, str | None]:
    checked: dict[str, str | None] = {}
    for category in ("emergency", "planned"):
        res = snapshot.datasets.get(f"{category}/{slice_name}")
        raw_gen = res.payload.get("generated_at") if res and isinstance(res.payload, dict) else None
        checked[category] = raw_gen if isinstance(raw_gen, str) and raw_gen else None
    return checked


def _build_sections_and_counts(
    slices: dict[str, AddressSlice | None],
    profile: Profile | None,
    subqueue_tree: SubqueueTree | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int], str | None]:
    counts = _zero_counts()
    sections_map: dict[tuple[int, str], dict[str, Any]] = {}
    seen_uids: set[str] = set()
    settlement_ids: set[str] = set()
    latest_change_dt: datetime | None = None
    latest_change_iso: str | None = None

    for category in ("emergency", "planned"):
        model = slices.get(category)
        if model is None:
            continue
        for event in model.events:
            if event.state not in ACTIVE_EVENT_STATES or event.starts_at is None:
                continue
            if event.event_uid in seen_uids:
                continue
            seen_uids.add(event.event_uid)

            sid = event.territory.settlement_id
            display_name, bare_name = _settlement_display(profile, sid, event.territory.settlement)
            info = profile.settlements.get(sid) if profile else None
            is_admin = (
                info is not None and info.okrug_id is None
            ) or event.territory.unit_type == "administrative_center"

            if is_admin:
                unit_type = "administrative_center"
                okrug_id: str | None = None
                section_name = display_name
                section_key = (0, sid)
            else:
                unit_type = "starostynskyi_okrug"
                okrug_id = (info.okrug_id if info else None) or event.territory.okrug_id
                section_name = (
                    (info.okrug_name if info else None)
                    or event.territory.okrug_name
                    or msg("telegram.okrug.other_settlements")
                )
                section_key = (1, okrug_id or section_name)

            section_bucket = sections_map.setdefault(
                section_key,
                {
                    "unit_type": unit_type,
                    "okrug_id": okrug_id,
                    "name": section_name,
                    "_settlements": {},
                },
            )
            settlement_bucket = section_bucket["_settlements"].setdefault(
                sid,
                {
                    "settlement_id": sid,
                    "name": display_name,
                    "_bare": bare_name,
                    "_events": [],
                },
            )

            changed_at, last_change_type = _event_change_meta(event)
            changed_dt = parse_dt(changed_at)
            if changed_dt is not None and (
                latest_change_dt is None or changed_dt > latest_change_dt
            ):
                latest_change_dt = changed_dt
                latest_change_iso = changed_at

            streets = _street_items(event, subqueue_tree)
            event_payload: dict[str, Any] = {
                "id": event.event_uid,
                "kind": event.kind,
                "state": event.state,
                "is_overdue": event.is_overdue,
                "starts_at": event.starts_at.astimezone(KYIV).isoformat(),
                "ends_at": event.ends_at.astimezone(KYIV).isoformat() if event.ends_at else None,
                "resolved_at": None,
                "changed_at": changed_at,
                "last_change_type": last_change_type,
                "streets": streets,
            }
            sort_key = (
                0 if event.state == "active" else 1,
                0 if event.kind == "emergency" else 1,
                event.starts_at.astimezone(KYIV),
                event.event_uid,
            )
            settlement_bucket["_events"].append((sort_key, event_payload))

            counts["total_events"] += 1
            if event.state == "active":
                if event.kind == "emergency":
                    counts["emergency_active"] += 1
                else:
                    counts["planned_active"] += 1
            else:
                counts["upcoming"] += 1
            settlement_ids.add(sid)
            counts["houses"] += sum(int(item["houses_count"]) for item in streets)

    counts["settlements"] = len(settlement_ids)

    ordered_sections: list[dict[str, Any]] = []
    for _key, bucket in sorted(
        sections_map.items(),
        key=lambda pair: (pair[0][0], uk_sort_key(str(pair[1]["name"]))),
    ):
        settlements_list: list[dict[str, Any]] = []
        for s_bucket in sorted(
            bucket["_settlements"].values(),
            key=lambda item: uk_sort_key(str(item["_bare"])),
        ):
            ordered_events = [
                item[1] for item in sorted(s_bucket["_events"], key=lambda pair: pair[0])
            ]
            settlements_list.append(
                {
                    "settlement_id": s_bucket["settlement_id"],
                    "name": s_bucket["name"],
                    "events": ordered_events,
                }
            )
        ordered_sections.append(
            {
                "unit_type": bucket["unit_type"],
                "okrug_id": bucket["okrug_id"],
                "name": bucket["name"],
                "settlements": settlements_list,
            }
        )
    return ordered_sections, counts, latest_change_iso


def _comparable(payload: dict[str, Any]) -> dict[str, Any]:
    cleaned = copy.deepcopy(payload)
    cleaned.pop("generated_at", None)
    cleaned.pop("sources_checked_at", None)
    return cleaned


def build_display_slice(
    *,
    slice_name: str,
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    profile: Profile | None,
    ctx: RunContext,
    existing: dict[str, Any] | None,
    subqueue_tree: SubqueueTree | None = None,
    validator: SchemaValidator | None = None,
) -> DisplaySliceBuild:
    """Build one display 1.0 outage slice (``today`` or ``tomorrow``)."""
    validator = validator or SchemaValidator()
    target_date = (ctx.today if slice_name == "today" else ctx.tomorrow).isoformat()
    em_key = f"emergency/{slice_name}"
    pl_key = f"planned/{slice_name}"
    em_res = snapshot.datasets.get(em_key)
    pl_res = snapshot.datasets.get(pl_key)
    em_slice = address_slices.get(em_key)
    pl_slice = address_slices.get(pl_key)

    if em_res is not None and pl_res is not None and em_res.usable and pl_res.usable:
        if em_slice is None or pl_slice is None:
            status = "error"
            sections: list[dict[str, Any]] = []
            counts = _zero_counts()
            last_change_at: str | None = None
        else:
            status = "ok"
            sections, counts, last_change_at = _build_sections_and_counts(
                {"emergency": em_slice, "planned": pl_slice}, profile, subqueue_tree
            )
    elif (
        em_res is not None
        and pl_res is not None
        and em_res.error is None
        and pl_res.error is None
        and em_res.status in {"ok", "waiting"}
        and pl_res.status in {"ok", "waiting"}
    ):
        status = "waiting"
        usable_slices: dict[str, AddressSlice | None] = {
            "emergency": em_slice if em_res.usable else None,
            "planned": pl_slice if pl_res.usable else None,
        }
        sections, counts, last_change_at = _build_sections_and_counts(
            usable_slices, profile, subqueue_tree
        )
    else:
        if existing is not None and existing.get("date") == target_date:
            return DisplaySliceBuild(
                slice_name=slice_name,
                action="frozen",
                reason=f"{slice_name}_invalid_keep_existing",
            )
        any_stale = any(res is not None and res.status == "stale" for res in (em_res, pl_res))
        older_existing = existing is not None and existing.get("date") != target_date
        status = "stale" if any_stale or older_existing else "error"
        sections = []
        counts = _zero_counts()
        last_change_at = None

    candidate: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset": "display",
        "slice": slice_name,
        "date": target_date,
        "generated_at": ctx.now.isoformat(),
        "last_change_at": last_change_at,
        "sources_checked_at": _sources_checked_at(snapshot, slice_name),
        "status": status,
        "counts": counts,
        "sections": sections,
    }
    if slice_name == "tomorrow":
        candidate["upcoming_preview"] = {
            "events_count": 0,
            "next_date": None,
            "horizon_to": None,
        }

    errors = validator.validate_own(DISPLAY_SCHEMA, candidate)
    if errors:
        raise PublisherError(f"display/{slice_name} schema: {errors[0]}")

    if existing is not None and _comparable(existing) == _comparable(candidate):
        return DisplaySliceBuild(
            slice_name=slice_name,
            action="unchanged",
            payload=existing,
            reason="payload_unchanged",
        )

    return DisplaySliceBuild(
        slice_name=slice_name,
        action="created" if existing is None else "edited",
        payload=candidate,
        payload_bytes=serialize_feed(candidate),
    )


def build_display(
    *,
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    profile: Profile | None,
    ctx: RunContext,
    existing_today: dict[str, Any] | None,
    existing_tomorrow: dict[str, Any] | None,
    subqueue_tree: SubqueueTree | None = None,
    validator: SchemaValidator | None = None,
) -> DisplayBuild:
    """Build both display slices; fails closed when the community profile is missing."""
    if profile is None:
        raise PublisherError("community profile unavailable for the display feed")
    today_build = build_display_slice(
        slice_name="today",
        snapshot=snapshot,
        address_slices=address_slices,
        profile=profile,
        ctx=ctx,
        existing=existing_today,
        subqueue_tree=subqueue_tree,
        validator=validator,
    )
    tomorrow_build = build_display_slice(
        slice_name="tomorrow",
        snapshot=snapshot,
        address_slices=address_slices,
        profile=profile,
        ctx=ctx,
        existing=existing_tomorrow,
        subqueue_tree=subqueue_tree,
        validator=validator,
    )
    return DisplayBuild(today=today_build, tomorrow=tomorrow_build)


def display_alert_keys(build: DisplayBuild) -> list[str]:
    """Return alert keys for frozen, stale, or errored display slices."""
    keys: list[str] = []
    for slice_build, key in (
        (build.today, DISPLAY_TODAY_KEY),
        (build.tomorrow, DISPLAY_TOMORROW_KEY),
    ):
        if slice_build.action == "frozen" or (
            slice_build.action in {"created", "edited"}
            and isinstance(slice_build.payload, dict)
            and slice_build.payload.get("status") in {"stale", "error"}
        ):
            keys.append(key)
    return keys


def write_display(feed_dir: Path, build: DisplayBuild) -> None:
    """Write changed display slice files atomically under ``data/display/``."""
    for slice_build in (build.today, build.tomorrow):
        if slice_build.payload_bytes is not None:
            _atomic_write(
                _display_path(feed_dir, slice_build.slice_name),
                slice_build.payload_bytes,
            )
