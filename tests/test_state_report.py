"""State store and run-report tests (TZ sections 6.2, 9.1).

Traceability: INV-REP-001, INV-STATE-002, REQ-STATE-001
"""

import json
from datetime import datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from publisher.errors import StateCorrupt
from publisher.report import build_report
from publisher.runner import run_core
from publisher.source import FixtureFetcher, SourceClient
from publisher.state import FileStateStore, empty_state, touch_successful_runs
from publisher.timectx import KYIV, RunContext
from publisher.validation import SchemaValidator

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CTX = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))


def test_file_state_roundtrip(tmp_path: Path) -> None:
    store = FileStateStore(tmp_path / "state.json")
    assert store.read() == empty_state()
    state = store.read()
    touch_successful_runs(state, "2026-12-11T10:00:00+02:00", ["emergency/today"])
    store.write(state)
    reread = store.read()
    assert reread["last_successful_runs"]["source:emergency/today"] == "2026-12-11T10:00:00+02:00"


def test_file_state_rejects_corrupt_content(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = FileStateStore(path)
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(StateCorrupt):
        store.read()
    path.write_text(json.dumps({"unexpected": True}), encoding="utf-8")
    with pytest.raises(StateCorrupt):
        store.read()
    with pytest.raises(StateCorrupt):
        store.write({"unexpected": True})


def test_state_v1_is_migrated_on_read(tmp_path: Path) -> None:
    """ADR-0003: old v1 state documents are upgraded in memory, not rejected."""
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "cover_published_date": None,
                "last_rotation_date": None,
                "last_successful_runs": {},
                "materials": [],
            }
        ),
        encoding="utf-8",
    )
    state = FileStateStore(path).read()
    assert state["schema_version"] == 2
    assert state["day_log"] == []


def test_corrupt_state_fails_without_rewriting_state(tmp_path: Path) -> None:
    """REQ-STATE-001: damaged memory stops channels and is never overwritten."""
    path = tmp_path / "state.json"
    path.write_text("not json", encoding="utf-8")
    fetcher = FixtureFetcher(FIXTURES)
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=FileStateStore(path),
        write_state=True,
    )
    assert run.result == "failed"
    assert run.fatal_error is not None and run.fatal_error.startswith("state:")
    assert path.read_text(encoding="utf-8") == "not json"


def test_corrupt_state_stops_channels_and_updates_feed(tmp_path: Path) -> None:
    """REQ-STATE-001: corrupt state never calls Telegram/Facebook but refreshes feed."""
    path = tmp_path / "state.json"
    path.write_text("not json", encoding="utf-8")
    feed_dir = tmp_path / "feed"
    calls: list[str] = []

    class _NoCallChannel:
        def __getattr__(self, name: str):
            def _fail(*args: object, **kwargs: object) -> None:
                calls.append(name)
                raise AssertionError(f"channel method {name} must not be called")

            return _fail

    fetcher = FixtureFetcher(FIXTURES)
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=FileStateStore(path),
        write_state=True,
        telegram_client=_NoCallChannel(),  # type: ignore[arg-type]
        facebook_client=_NoCallChannel(),  # type: ignore[arg-type]
        feed_dir=feed_dir,
    )
    assert run.result == "failed"
    assert run.fatal_error is not None and run.fatal_error.startswith("state:")
    assert path.read_text(encoding="utf-8") == "not json"
    assert calls == []
    assert (feed_dir / "data" / "daily.json").exists()
    meta_path = feed_dir / "data" / "meta.json"
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["publisher"]["result"] == "failed"


def test_core_report_matches_schema_and_hides_secrets() -> None:
    fetcher = FixtureFetcher(FIXTURES)
    source = SourceClient(fetcher, fetcher)
    run = run_core(source=source, ctx=CTX, mode="dry-run")
    assert run.result == "ok"
    assert run.address_slices["emergency/today"].date == "2026-12-11"
    assert run.gpv_slices["gpv/today"].status == "updated"
    assert run.profile is not None

    schema = json.loads(
        (FIXTURES.parent / "schemas" / "RUN_REPORT_v1.schema.json").read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    assert list(validator.iter_errors(run.report)) == []
    dumped = json.dumps(run.report).lower()
    assert "chat_id" not in dumped and "bot_token" not in dumped and "page_id" not in dumped


def test_report_builder_validates() -> None:
    fetcher = FixtureFetcher(FIXTURES)
    snapshot = SourceClient(fetcher, fetcher).collect(CTX)
    report = build_report(
        run_id=CTX.run_id(),
        started_at=CTX.now,
        finished_at=CTX.now,
        mode="dry-run",
        result="ok",
        snapshot=snapshot,
        profile_error=None,
        config={},
        validator=SchemaValidator(),
    )
    assert report["datasets"]["gpv/tomorrow"]["status"] == "waiting"
    assert report["datasets"]["gpv/tomorrow"]["unparsed_notice"] is None
