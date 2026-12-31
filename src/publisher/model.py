"""Canonical in-memory model of verified parser payloads (TZ section 2.3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from publisher.timectx import parse_dt


def _str(node: dict[str, Any], key: str) -> str:
    value = node.get(key)
    return value if isinstance(value, str) else ""


def _opt_str(node: dict[str, Any], key: str) -> str | None:
    value = node.get(key)
    return value if isinstance(value, str) else None


def _dict(node: dict[str, Any], key: str) -> dict[str, Any]:
    value = node.get(key)
    return value if isinstance(value, dict) else {}


def _list(node: dict[str, Any], key: str) -> list[Any]:
    value = node.get(key)
    return value if isinstance(value, list) else []


@dataclass(frozen=True)
class Address:
    """One street address of an event; text taken verbatim from the source."""

    street: str
    houses: tuple[str, ...]
    houses_display: str
    address_status: str


@dataclass(frozen=True)
class Territory:
    """Event territory reference."""

    community_id: str
    settlement_id: str
    settlement: str
    unit_type: str
    okrug_id: str | None
    okrug_name: str | None


@dataclass(frozen=True)
class Event:
    """One parser event (identity is ``event_uid`` verbatim)."""

    event_uid: str
    event_id: str
    kind: str
    state: str
    is_overdue: bool
    starts_at: datetime | None
    ends_at: datetime | None
    resolved_at: datetime | None
    territory: Territory
    addresses: tuple[Address, ...]
    changes: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class AddressSlice:
    """Parsed emergency/planned slice for one target date."""

    key: str
    date: str
    status: str
    events: tuple[Event, ...]


@dataclass(frozen=True)
class IntervalRange:
    """One GPV outage interval, ``HH:MM`` bounds as in the source."""

    start: str
    end: str


@dataclass(frozen=True)
class SubQueue:
    """One GPV subqueue: 48-slot grid plus derived intervals."""

    queue_id: str
    grid_48: str
    intervals: tuple[IntervalRange, ...]


@dataclass(frozen=True)
class GpvSlice:
    """Parsed GPV slice for one target date."""

    key: str
    date: str
    status: str
    unparsed_notice: str | None
    subqueues: dict[str, SubQueue]


@dataclass(frozen=True)
class SettlementInfo:
    """One settlement from the community profile."""

    settlement_id: str
    name: str
    prefix: str
    profile_type: str
    okrug_name: str | None
    okrug_id: str | None = None


@dataclass(frozen=True)
class Profile:
    """Community profile index by settlement id."""

    community_id: str
    community_name: str
    settlements: dict[str, SettlementInfo]


def _parse_event(node: dict[str, Any]) -> Event:
    territory_raw = _dict(node, "territory")
    territory = Territory(
        community_id=_str(territory_raw, "community_id"),
        settlement_id=_str(territory_raw, "settlement_id"),
        settlement=_str(territory_raw, "settlement"),
        unit_type=_str(territory_raw, "unit_type"),
        okrug_id=_opt_str(territory_raw, "okrug_id"),
        okrug_name=_opt_str(territory_raw, "okrug_name"),
    )
    addresses = tuple(
        Address(
            street=_str(item, "street"),
            houses=tuple(str(h) for h in item.get("houses", []))
            if isinstance(item.get("houses"), list)
            else (),
            houses_display=_str(item, "houses_display"),
            address_status=_str(item, "address_status"),
        )
        for item in _list(node, "addresses")
        if isinstance(item, dict)
    )
    changes = tuple(item for item in _list(node, "changes") if isinstance(item, dict))
    return Event(
        event_uid=_str(node, "event_uid"),
        event_id=_str(node, "event_id"),
        kind=_str(node, "kind"),
        state=_str(node, "state"),
        is_overdue=bool(node.get("is_overdue", False)),
        starts_at=parse_dt(_opt_str(node, "starts_at")),
        ends_at=parse_dt(_opt_str(node, "ends_at")),
        resolved_at=parse_dt(_opt_str(node, "resolved_at")),
        territory=territory,
        addresses=addresses,
        changes=changes,
    )


def parse_address_slice(key: str, payload: dict[str, Any]) -> AddressSlice:
    """Build the model from an integrity-ok address slice payload."""
    events = tuple(
        _parse_event(item) for item in _list(payload, "events") if isinstance(item, dict)
    )
    return AddressSlice(
        key=key,
        date=_str(payload, "date"),
        status=_str(payload, "status"),
        events=events,
    )


def parse_gpv_slice(key: str, payload: dict[str, Any]) -> GpvSlice:
    """Build the model from an integrity-ok GPV slice payload."""
    subqueues: dict[str, SubQueue] = {}
    raw_subqueues = payload.get("subqueues")
    if isinstance(raw_subqueues, dict):
        for queue_id, node in raw_subqueues.items():
            if not isinstance(node, dict):
                continue
            intervals = tuple(
                IntervalRange(start=_str(item, "from"), end=_str(item, "to"))
                for item in _list(node, "intervals")
                if isinstance(item, dict)
            )
            subqueues[str(queue_id)] = SubQueue(
                queue_id=str(queue_id),
                grid_48=_str(node, "grid_48"),
                intervals=intervals,
            )
    return GpvSlice(
        key=key,
        date=_str(payload, "date"),
        status=_str(payload, "status"),
        unparsed_notice=_opt_str(payload, "unparsed_notice"),
        subqueues=subqueues,
    )


def parse_profile(payload: dict[str, Any]) -> Profile:
    """Index profile settlements (administrative center + okrugs) by id."""
    community = _dict(payload, "community")
    settlements: dict[str, SettlementInfo] = {}

    def add(node: dict[str, Any], okrug_name: str | None, okrug_id: str | None) -> None:
        settlement_id = _str(node, "settlement_id")
        if settlement_id:
            settlements[settlement_id] = SettlementInfo(
                settlement_id=settlement_id,
                name=_str(node, "name"),
                prefix=_str(node, "prefix"),
                profile_type=_str(node, "type"),
                okrug_name=okrug_name,
                okrug_id=okrug_id,
            )

    add(_dict(payload, "administrative_center"), None, None)
    for okrug in _list(payload, "starostynski_okruhy"):
        if not isinstance(okrug, dict):
            continue
        okrug_name = _opt_str(okrug, "name")
        okrug_id = _opt_str(okrug, "okrug_id")
        for settlement in _list(okrug, "settlements"):
            if isinstance(settlement, dict):
                add(settlement, okrug_name, okrug_id)
    return Profile(
        community_id=_str(community, "community_id"),
        community_name=_str(community, "name"),
        settlements=settlements,
    )


@dataclass(frozen=True)
class SubqueueTree:
    """Residential house-count directory indexed by settlement and street name."""

    by_settlement: dict[str, dict[str, frozenset[str]]]

    def houses_for(self, settlement_id: str, street_name: str) -> frozenset[str] | None:
        """Return registered residential house numbers for one street, or None."""
        streets = self.by_settlement.get(settlement_id)
        if streets is None:
            return None
        return streets.get(street_name.strip().lower())


def parse_subqueue_tree(payload: dict[str, Any]) -> SubqueueTree:
    """Index ``subqueues/tree`` residential houses by settlement and street/alias."""
    by_settlement: dict[str, dict[str, frozenset[str]]] = {}

    def index_settlement(node: dict[str, Any]) -> None:
        settlement_id = _str(node, "settlement_id")
        if not settlement_id:
            return
        streets_raw = _dict(node, "streets")
        streets_idx: dict[str, frozenset[str]] = {}
        aliases_to_add: list[tuple[str, frozenset[str]]] = []
        for street_name, entry in streets_raw.items():
            if not isinstance(street_name, str) or not isinstance(entry, dict):
                continue
            houses_raw = entry.get("houses")
            if not isinstance(houses_raw, dict):
                continue
            houses = frozenset(str(house).strip() for house in houses_raw if str(house).strip())
            canonical_key = street_name.strip().lower()
            if canonical_key:
                streets_idx[canonical_key] = houses
            raw_aliases = entry.get("aliases")
            if isinstance(raw_aliases, list):
                for alias in raw_aliases:
                    if isinstance(alias, str) and alias.strip():
                        aliases_to_add.append((alias.strip().lower(), houses))
        for alias_key, houses in aliases_to_add:
            streets_idx.setdefault(alias_key, houses)
        by_settlement[settlement_id] = streets_idx

    index_settlement(_dict(payload, "administrative_center"))
    for okrug in _list(payload, "starostynski_okruhy"):
        if not isinstance(okrug, dict):
            continue
        for settlement in _list(okrug, "settlements"):
            if isinstance(settlement, dict):
                index_settlement(settlement)
    return SubqueueTree(by_settlement=by_settlement)
