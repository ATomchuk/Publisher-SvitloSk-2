"""Cumulative day log of source events (ADR-0003).

Every verified ``today`` address slice contributes event snapshots keyed by
``(target date, category, event_uid)``. Forecast ``tomorrow`` slices are
excluded so carryover or forecast anomalies never pollute the next day's
historical journal before that day begins. An event never disappears from the
log while its day is open, even when the latest slice no longer contains it:
the log is the source for finalizing a closed day (full journal text) and for
future weekly statistics. The log lives in ``state["day_log"]`` (``STATE_v2``).
"""

from __future__ import annotations

from typing import Any

from publisher.model import Address, AddressSlice, Event, Territory
from publisher.timectx import RunContext, iso, parse_dt

CATEGORIES = ("emergency", "planned")
SLICES = ("today",)


def event_to_record(event: Event) -> dict[str, Any]:
    """Serialize one event into a JSON-safe snapshot for the day log."""
    return {
        "event_uid": event.event_uid,
        "event_id": event.event_id,
        "kind": event.kind,
        "state": event.state,
        "is_overdue": event.is_overdue,
        "starts_at": iso(event.starts_at) if event.starts_at else None,
        "ends_at": iso(event.ends_at) if event.ends_at else None,
        "resolved_at": iso(event.resolved_at) if event.resolved_at else None,
        "territory": {
            "community_id": event.territory.community_id,
            "settlement_id": event.territory.settlement_id,
            "settlement": event.territory.settlement,
            "unit_type": event.territory.unit_type,
            "okrug_id": event.territory.okrug_id,
            "okrug_name": event.territory.okrug_name,
        },
        "addresses": [
            {
                "street": address.street,
                "houses": list(address.houses),
                "houses_display": address.houses_display,
                "address_status": address.address_status,
            }
            for address in event.addresses
        ],
    }


def event_from_record(record: dict[str, Any]) -> Event:
    """Rebuild the event model from a stored day-log snapshot."""
    territory_raw = record.get("territory")
    territory_data = territory_raw if isinstance(territory_raw, dict) else {}
    addresses_raw = record.get("addresses")
    addresses = tuple(
        Address(
            street=str(item.get("street", "")),
            houses=tuple(str(house) for house in item.get("houses", []))
            if isinstance(item.get("houses"), list)
            else (),
            houses_display=str(item.get("houses_display", "")),
            address_status=str(item.get("address_status", "")),
        )
        for item in (addresses_raw if isinstance(addresses_raw, list) else [])
        if isinstance(item, dict)
    )
    starts_at = record.get("starts_at")
    ends_at = record.get("ends_at")
    resolved_at = record.get("resolved_at")
    return Event(
        event_uid=str(record.get("event_uid", "")),
        event_id=str(record.get("event_id", "")),
        kind=str(record.get("kind", "")),
        state=str(record.get("state", "")),
        is_overdue=bool(record.get("is_overdue", False)),
        starts_at=parse_dt(starts_at if isinstance(starts_at, str) else None),
        ends_at=parse_dt(ends_at if isinstance(ends_at, str) else None),
        resolved_at=parse_dt(resolved_at if isinstance(resolved_at, str) else None),
        territory=Territory(
            community_id=str(territory_data.get("community_id", "")),
            settlement_id=str(territory_data.get("settlement_id", "")),
            settlement=str(territory_data.get("settlement", "")),
            unit_type=str(territory_data.get("unit_type", "")),
            okrug_id=territory_data.get("okrug_id")
            if isinstance(territory_data.get("okrug_id"), str)
            else None,
            okrug_name=territory_data.get("okrug_name")
            if isinstance(territory_data.get("okrug_name"), str)
            else None,
        ),
        addresses=addresses,
        changes=(),
    )


def merge_day_log(
    state: dict[str, Any],
    *,
    address_slices: dict[str, AddressSlice],
    ctx: RunContext,
) -> int:
    """Merge verified ``today`` slices into the cumulative log; returns entries seen.

    Forecast ``tomorrow`` slices are intentionally excluded so anomalies in
    tomorrow/carryover data never leak into the next day's historical journal.
    """
    log = state.get("day_log")
    if not isinstance(log, list):
        log = []
        state["day_log"] = log
    if not state.get("day_log_started_at"):
        state["day_log_started_at"] = iso(ctx.now)
    index: dict[tuple[Any, Any, Any], dict[str, Any]] = {}
    for entry in log:
        if isinstance(entry, dict):
            index[(entry.get("date"), entry.get("category"), entry.get("event_uid"))] = entry
    stamp = iso(ctx.now)
    seen = 0
    for category in CATEGORIES:
        for suffix in SLICES:
            target = ctx.today
            model = address_slices.get(f"{category}/{suffix}")
            if model is None:
                continue
            for event in model.events:
                key = (target.isoformat(), category, event.event_uid)
                snapshot = event_to_record(event)
                existing = index.get(key)
                if existing is None:
                    entry = {
                        "date": target.isoformat(),
                        "category": category,
                        "event_uid": event.event_uid,
                        "event": snapshot,
                        "first_seen_at": stamp,
                        "last_seen_at": stamp,
                    }
                    log.append(entry)
                    index[key] = entry
                else:
                    existing["event"] = snapshot
                    existing["last_seen_at"] = stamp
                seen += 1
    return seen


def events_for_date(state: dict[str, Any], date_iso: str) -> dict[str, list[Event]]:
    """Return logged events of one date grouped by category."""
    grouped: dict[str, list[Event]] = {category: [] for category in CATEGORIES}
    log = state.get("day_log")
    if not isinstance(log, list):
        return grouped
    for entry in log:
        if not isinstance(entry, dict) or entry.get("date") != date_iso:
            continue
        category = str(entry.get("category", ""))
        snapshot = entry.get("event")
        if category not in grouped or not isinstance(snapshot, dict):
            continue
        grouped[category].append(event_from_record(snapshot))
    return grouped


def prune_day_log(state: dict[str, Any], *, before_date_iso: str) -> int:
    """Drop log entries older than ``before_date_iso``; returns removed count."""
    log = state.get("day_log")
    if not isinstance(log, list):
        return 0
    keep = [
        entry
        for entry in log
        if not (isinstance(entry, dict) and str(entry.get("date", "")) < before_date_iso)
    ]
    removed = len(log) - len(keep)
    state["day_log"] = keep
    return removed
