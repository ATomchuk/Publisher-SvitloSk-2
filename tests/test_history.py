"""History retention and journal-file tests (ADR-0006).

Traceability: REQ-STATE-003, REQ-STATE-005
"""

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from publisher.history import (
    HISTORY_RETENTION_DAYS,
    append_report,
    apply_retention,
    archive_legacy_records,
    journal_entries,
    retention_cutoff,
    write_journal,
)
from publisher.state import empty_state
from publisher.timectx import KYIV, RunContext

CTX = RunContext.fix(now=datetime(2026, 12, 16, 10, 0, tzinfo=KYIV))


def _material(key: str, target: str, *, channel: str = "telegram", state: str = "active") -> dict:
    return {
        "material_key": key,
        "channel": channel,
        "target_date": target,
        "role": "city",
        "content_hash": "0" * 64,
        "op_state": state,
    }


def _log_entry(day: str, uid: str) -> dict:
    return {"date": day, "category": "emergency", "event_uid": uid, "event": {}}


def test_retention_cutoff_is_35_days() -> None:
    assert HISTORY_RETENTION_DAYS == 35
    assert retention_cutoff(CTX) == (date(2026, 12, 16) - timedelta(days=35)).isoformat()


def test_archive_legacy_records_only_marks_old_active_and_frozen() -> None:
    state = empty_state()
    state["materials"] = [
        _material("telegram:cover:2026-12-01", "2026-12-01", state="active"),
        _material(
            "facebook:cover_post:2026-12-01", "2026-12-01", channel="facebook", state="frozen"
        ),
        _material("telegram:cover:2026-12-15", "2026-12-15", state="active"),
        _material("telegram:cover:2026-12-01:arch", "2026-12-01", state="archived"),
        _material("telegram:cover:2026-12-01:unknown", "2026-12-01", state="unknown_outcome"),
    ]
    archived = archive_legacy_records(state, ctx=CTX)
    assert archived == 2
    by_key = {material["material_key"]: material for material in state["materials"]}
    assert by_key["telegram:cover:2026-12-01"]["op_state"] == "archived"
    assert by_key["telegram:cover:2026-12-01"]["op_reason"] == "day closed (legacy)"
    assert by_key["facebook:cover_post:2026-12-01"]["op_state"] == "archived"
    assert by_key["telegram:cover:2026-12-15"]["op_state"] == "active"
    assert by_key["telegram:cover:2026-12-01:unknown"]["op_state"] == "unknown_outcome"


def test_apply_retention_prunes_log_and_materials_but_keeps_pending() -> None:
    state = empty_state()
    state["day_log"] = [
        _log_entry("2026-10-01", "old-1"),
        _log_entry("2026-12-10", "recent-1"),
    ]
    state["materials"] = [
        _material("telegram:cover:2026-10-01", "2026-10-01", state="archived"),
        _material("telegram:cover:2026-10-02", "2026-10-02", state="cleanup_pending"),
        _material("telegram:cover:2026-12-10", "2026-12-10", state="archived"),
        _material("feed:daily_contract", None, channel="feed", state="active"),
    ]
    removed = apply_retention(state, ctx=CTX)
    assert removed["day_log"] == 1
    assert removed["materials"] == 1
    keys = {material["material_key"] for material in state["materials"]}
    assert keys == {
        "telegram:cover:2026-10-02",
        "telegram:cover:2026-12-10",
        "feed:daily_contract",
    }
    uids = {entry["event_uid"] for entry in state["day_log"]}
    assert uids == {"recent-1"}


def test_apply_retention_prunes_old_journal_and_reports_files(tmp_path: Path) -> None:
    """REQ-STATE-003: history files outside the 35-day window are removed."""
    state = empty_state()
    journal = tmp_path / "journal"
    reports = tmp_path / "reports"
    journal.mkdir()
    reports.mkdir()
    (journal / "2026-10-01.json").write_text("{}", encoding="utf-8")
    (journal / "2026-12-10.json").write_text("{}", encoding="utf-8")
    (journal / "README.txt").write_text("keep", encoding="utf-8")
    (reports / "2026-10-01.jsonl").write_text("{}\n", encoding="utf-8")
    (reports / "2026-12-10.jsonl").write_text("{}\n", encoding="utf-8")
    (reports / "notes.txt").write_text("keep", encoding="utf-8")

    removed = apply_retention(state, ctx=CTX, history_dir=tmp_path)

    assert removed["journal"] == 1 and removed["reports"] == 1
    assert not (journal / "2026-10-01.json").exists()
    assert not (reports / "2026-10-01.jsonl").exists()
    assert (journal / "2026-12-10.json").exists()
    assert (reports / "2026-12-10.jsonl").exists()
    assert (journal / "README.txt").exists() and (reports / "notes.txt").exists()


def test_write_journal_creates_sorted_snapshot(tmp_path: Path) -> None:
    state = empty_state()
    state["day_log"] = [
        _log_entry("2026-12-15", "b"),
        _log_entry("2026-12-15", "a"),
        _log_entry("2026-12-14", "c"),
    ]
    path = write_journal(state, date_iso="2026-12-15", history_dir=tmp_path)
    assert path is not None and path.name == "2026-12-15.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["kind"] == "svitlosk.journal"
    assert payload["date"] == "2026-12-15"
    assert [entry["event_uid"] for entry in payload["entries"]] == ["a", "b"]
    assert journal_entries(state, "2026-12-13") == []

    missing = write_journal(state, date_iso="2026-12-13", history_dir=tmp_path)
    assert missing is None


def test_write_journal_records_empty_day_covered_by_log(tmp_path: Path) -> None:
    """REQ-STATE-005: a closed empty day gets an explicit empty journal."""
    state = empty_state()
    state["day_log_started_at"] = "2026-12-09T00:05:00+02:00"
    path = write_journal(state, date_iso="2026-12-10", history_dir=tmp_path)
    assert path is not None
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["date"] == "2026-12-10" and payload["entries"] == []
    # A day before the log started has nothing trustworthy to snapshot.
    assert write_journal(state, date_iso="2026-12-09", history_dir=tmp_path) is None


def test_append_report_keeps_one_line_per_run(tmp_path: Path) -> None:
    first = {"run_id": "1", "result": "ok"}
    second = {"run_id": "2", "result": "partial"}
    append_report(first, history_dir=tmp_path, run_date=date(2026, 12, 16))
    append_report(second, history_dir=tmp_path, run_date=date(2026, 12, 16))
    path = tmp_path / "reports" / "2026-12-16.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [line["run_id"] for line in lines] == ["1", "2"]
