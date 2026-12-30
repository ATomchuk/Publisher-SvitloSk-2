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


def test_merge_covers_both_categories_and_ignores_tomorrow() -> None:
    state = empty_state()
    planned_today = _event("pl-1", kind="planned")
    emergency_tomorrow = _event("em-tomorrow", kind="emergency")
    planned_tomorrow = _event("pl-tomorrow", kind="planned")
    merge_day_log(
        state,
        address_slices={
            "emergency/today": _slice("emergency/today", [_event("em-1")]),
            "planned/today": _slice("planned/today", [planned_today]),
            "emergency/tomorrow": AddressSlice(
                key="emergency/tomorrow",
                date="2026-12-12",
                status="ok",
                events=(emergency_tomorrow,),
            ),
            "planned/tomorrow": AddressSlice(
                key="planned/tomorrow",
                date="2026-12-12",
                status="ok",
                events=(planned_tomorrow,),
            ),
        },
        ctx=CTX,
    )
    recorded = {
        (entry["date"], entry["category"], entry["event_uid"]) for entry in state["day_log"]
    }
    assert recorded == {
        ("2026-12-11", "emergency", "em-1"),
        ("2026-12-11", "planned", "pl-1"),
    }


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


def test_vanished_event_keeps_message_and_appears_in_finalized_day() -> None:
    """REQ-TEL-013: vanished event never deletes its message and survives finalization."""
    from publisher.source import SourceSnapshot
    from publisher.telegram_apply import apply_telegram_texts, finalize_day
    from publisher.telegram_materials import build_telegram_drafts, render_drafts

    class _FakeTelegram:
        def __init__(self) -> None:
            self.sent: list[str] = []
            self.edited: list[tuple[str, str]] = []
            self.deleted: list[str] = []
            self.next_id = 100

        def send_message(self, text: str) -> str:
            self.next_id += 1
            self.sent.append(text)
            return str(self.next_id)

        def edit_message(self, remote_id: str, text: str) -> None:
            self.edited.append((remote_id, text))

        def send_photo(self, photo_bytes: bytes, caption: str) -> str:
            raise AssertionError("unexpected send_photo")

        def edit_caption(self, remote_id: str, caption: str) -> None:
            raise AssertionError("unexpected edit_caption")

        def pin_message(self, remote_id: str) -> None:
            pass

        def delete_message(self, remote_id: str) -> None:
            self.deleted.append(remote_id)

    state = empty_state()
    client = _FakeTelegram()
    state["day_log_started_at"] = "2026-12-10T00:00:00+02:00"

    # Step A (10:00): em-1 is published in a city message.
    ctx10 = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))
    slices_a = {"emergency/today": _slice("emergency/today", [_event("em-1")])}
    merge_day_log(state, address_slices=slices_a, ctx=ctx10)
    desired_a = render_drafts(
        build_telegram_drafts(
            snapshot=SourceSnapshot(),
            address_slices=slices_a,
            profile=None,
            ctx=ctx10,
        )
    )
    apply_telegram_texts(desired=desired_a, state=state, client=client, ctx=ctx10)
    city_rec = next(m for m in state["materials"] if m["role"] == "city")
    city_id = city_rec["remote_id"]
    assert city_id is not None
    assert "вул. Миру" in client.sent[-1]

    # Step B (11:00): em-1 vanishes from the slice without a completed status.
    ctx11 = RunContext.fix(now=datetime(2026, 12, 11, 11, 0, tzinfo=KYIV))
    slices_b = {"emergency/today": _slice("emergency/today", [])}
    merge_day_log(state, address_slices=slices_b, ctx=ctx11)
    desired_b = render_drafts(
        build_telegram_drafts(
            snapshot=SourceSnapshot(),
            address_slices=slices_b,
            profile=None,
            ctx=ctx11,
        )
    )
    apply_telegram_texts(desired=desired_b, state=state, client=client, ctx=ctx11)
    assert city_id not in client.deleted

    # Step C (00:05 next day): finalization preserves em-1 and archives the record.
    ctx_next = RunContext.fix(now=datetime(2026, 12, 12, 0, 5, tzinfo=KYIV))
    outcome = finalize_day(state=state, client=client, ctx=ctx_next)
    assert outcome is not None
    assert city_rec["op_state"] == "archived"
    assert city_id not in client.deleted
    final_texts = [t for rid, t in client.edited if rid == city_id]
    if final_texts:
        assert "вул. Миру" in final_texts[-1]
    else:
        assert "вул. Миру" in city_rec.get("last_text", "")
