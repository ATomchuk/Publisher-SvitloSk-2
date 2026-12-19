"""Cumulative day log tests (ADR-0003).

Traceability: INV-JRN-001, REQ-TEL-009, REQ-TEL-013
"""

from dataclasses import replace
from datetime import datetime

from publisher.daylog import event_to_record, events_for_date, merge_day_log, prune_day_log
from publisher.model import Address, AddressSlice, Event, Territory
from publisher.state import empty_state
from publisher.timectx import KYIV, RunContext

CTX = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))


def _event(
    uid: str, *, state: str = "active", street: str = "вул. Миру", kind: str = "emergency"
) -> Event:
    return Event(
        event_uid=uid,
        event_id=uid,
        kind=kind,
        state=state,
        is_overdue=False,
        starts_at=datetime(2026, 12, 11, 3, 25, tzinfo=KYIV),
        ends_at=datetime(2026, 12, 11, 4, 25, tzinfo=KYIV),
        resolved_at=None,
        territory=Territory(
            community_id="UA68040390000011141",
            settlement_id="UA68040390010084208",
            settlement="м. Старокостянтинів",
            unit_type="administrative_center",
            okrug_id=None,
            okrug_name=None,
        ),
        addresses=(
            Address(
                street=street,
                houses=("1",),
                houses_display="1",
                address_status="verified",
            ),
        ),
        changes=(),
    )


def _slice(name: str, events: list[Event]) -> AddressSlice:
    return AddressSlice(key=name, date="2026-12-11", status="ok", events=tuple(events))


def test_event_snapshot_roundtrip() -> None:
    record = event_to_record(_event("em-1"))
    assert record["event_uid"] == "em-1"
    assert record["territory"]["settlement_id"] == "UA68040390010084208"
    assert record["addresses"][0]["street"] == "вул. Миру"
    state = empty_state()
    state["day_log"] = [
        {
            "date": "2026-12-11",
            "category": "emergency",
            "event_uid": "em-1",
            "event": record,
            "first_seen_at": "2026-12-11T10:00:00+02:00",
            "last_seen_at": "2026-12-11T10:00:00+02:00",
        }
    ]
    events = events_for_date(state, "2026-12-11")["emergency"]
    assert [event.event_uid for event in events] == ["em-1"]
    assert events[0].addresses[0].houses == ("1",)


def test_merge_keeps_events_that_disappeared_from_the_slice() -> None:
    state = empty_state()
    merge_day_log(
        state,
        address_slices={"emergency/today": _slice("emergency/today", [_event("em-1")])},
        ctx=CTX,
    )
    assert [entry["event_uid"] for entry in state["day_log"]] == ["em-1"]
    # The next slice no longer contains em-1: it must stay in the log.
    merge_day_log(
        state,
        address_slices={"emergency/today": _slice("emergency/today", [_event("em-2")])},
        ctx=CTX,
    )
    assert [entry["event_uid"] for entry in state["day_log"]] == ["em-1", "em-2"]


def test_merge_updates_snapshot_and_keeps_first_seen() -> None:
    state = empty_state()
    merge_day_log(
        state,
        address_slices={"emergency/today": _slice("emergency/today", [_event("em-1")])},
        ctx=CTX,
    )
    first_seen = state["day_log"][0]["first_seen_at"]
    later = RunContext.fix(now=datetime(2026, 12, 11, 11, 0, tzinfo=KYIV))
    merge_day_log(
        state,
        address_slices={
            "emergency/today": _slice("emergency/today", [_event("em-1", state="completed")])
        },
        ctx=later,
    )
    entry = state["day_log"][0]
    assert len(state["day_log"]) == 1
    assert entry["event"]["state"] == "completed"
    assert entry["first_seen_at"] == first_seen
    assert entry["last_seen_at"] == later.now.isoformat()


def test_merge_covers_both_dates_and_categories() -> None:
    state = empty_state()
    planned_tomorrow = _event("pl-tomorrow", kind="planned")
    merge_day_log(
        state,
        address_slices={
            "emergency/today": _slice("emergency/today", [_event("em-1")]),
            "planned/tomorrow": AddressSlice(
                key="planned/tomorrow",
                date="2026-12-12",
                status="ok",
                events=(planned_tomorrow,),
            ),
        },
        ctx=CTX,
    )
    dates = {(entry["date"], entry["category"]) for entry in state["day_log"]}
    assert dates == {("2026-12-11", "emergency"), ("2026-12-12", "planned")}


def test_cross_day_event_is_logged_for_both_day_slices() -> None:
    """Owner decision 2026-12-18: an overnight event may belong to both days."""
    state = empty_state()
    cross = replace(
        _event("em-cross"),
        starts_at=datetime(2026, 12, 16, 15, 30, tzinfo=KYIV),
        ends_at=datetime(2026, 12, 17, 13, 0, tzinfo=KYIV),
    )
    ctx16 = RunContext.fix(now=datetime(2026, 12, 16, 23, 50, tzinfo=KYIV))
    ctx17 = RunContext.fix(now=datetime(2026, 12, 17, 8, 0, tzinfo=KYIV))
    merge_day_log(
        state,
        address_slices={"emergency/today": _slice("emergency/today", [cross])},
        ctx=ctx16,
    )
    merge_day_log(
        state,
        address_slices={"emergency/today": _slice("emergency/today", [cross])},
        ctx=ctx17,
    )
    dates = sorted(entry["date"] for entry in state["day_log"] if entry["event_uid"] == "em-cross")
    assert dates == ["2026-12-16", "2026-12-17"]


def test_prune_day_log_drops_old_dates() -> None:
    state = empty_state()
    state["day_log"] = [
        {"date": "2026-12-09", "category": "emergency", "event_uid": "old"},
        {"date": "2026-12-11", "category": "emergency", "event_uid": "new"},
    ]
    removed = prune_day_log(state, before_date_iso="2026-12-10")
    assert removed == 1
    assert [entry["event_uid"] for entry in state["day_log"]] == ["new"]
