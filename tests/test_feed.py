"""Data feed builder tests (TZ section 4.2; contract v2 — ADR-0005).

Traceability: INV-FEED-002, INV-FEED-003, INV-SRC-001, INV-SRC-004, REQ-FEED-001,
REQ-FEED-002, REQ-FEED-003, REQ-FEED-004, REQ-FEED-005, REQ-FEED-006,
REQ-FEED-008, REQ-SRC-002, REQ-SRC-005, REQ-SRC-007
"""

import hashlib
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from publisher.canonical import sha256_of_dataset
from publisher.feed import (
    EXPECT_UPDATE_EVERY_MINUTES,
    FEED_HEARTBEAT_MINUTES,
    STALE_AFTER_MINUTES,
    build_daily,
    feed_alert_keys,
    read_existing_daily,
    serialize_feed,
    write_feed,
)
from publisher.model import parse_address_slice, parse_profile
from publisher.runner import run_core
from publisher.source import FixtureFetcher, SourceClient
from publisher.state import FileStateStore
from publisher.timectx import KYIV, RunContext
from publisher.validation import SchemaValidator

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CTX_AM = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))
CTX_PM = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
CTX_AM_LATER = RunContext.fix(now=datetime(2026, 12, 11, 11, 30, tzinfo=KYIV))
VALIDATOR = SchemaValidator()


def _snapshot_and_slices(root: Path, ctx: RunContext):
    fetcher = FixtureFetcher(root)
    snapshot = SourceClient(fetcher, fetcher).collect(ctx)
    slices = {
        key: parse_address_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if item.usable and item.payload is not None and not key.startswith("gpv/")
    }
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    return snapshot, slices, profile


def _build(
    root: Path,
    ctx: RunContext,
    existing=None,
    *,
    existing_bytes: bytes | None = None,
    existing_meta: dict | None = None,
    run_id: str = "20261211T080000Z-test",
    result: str = "ok",
    data_age_seconds: int = 5,
    community_id: str | None = None,
    community_name: str | None = None,
):
    snapshot, slices, profile = _snapshot_and_slices(root, ctx)
    assert profile is not None
    return build_daily(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=ctx,
        existing_daily=existing,
        existing_daily_bytes=existing_bytes,
        existing_meta=existing_meta,
        run_id=run_id,
        result=result,
        data_age_seconds=data_age_seconds,
        community_id=community_id or profile.community_id,
        community_name=community_name or profile.community_name,
    )


def _meta_of(build) -> dict:
    assert build.meta_bytes is not None
    return json.loads(build.meta_bytes.decode("utf-8"))


def test_build_before_noon_tomorrow_waiting() -> None:
    build = _build(FIXTURES, CTX_AM)
    assert build.action == "created" and build.daily is not None
    daily = build.daily
    assert daily["status"] == "ok"
    assert daily["days"][0]["status"] == "ready"
    assert daily["days"][1]["status"] == "waiting"
    assert daily["days"][1]["localities"] == []
    assert VALIDATOR.validate_own("DATA_FEED_DAILY_v1.schema.json", daily) == []
    events = [e for loc in daily["days"][0]["localities"] for e in loc["events"]]
    assert events and all(e["id"].startswith(("em-", "pl-")) for e in events)
    assert all(isinstance(s, str) for e in events for s in e["streets"])
    meta = _meta_of(build)
    assert meta["schema_version"] == 2
    assert meta["daily"]["sha256"] == hashlib.sha256(build.daily_bytes).hexdigest()
    assert meta["daily"]["bytes"] == len(build.daily_bytes)
    assert meta["daily"]["schema_version"] == 1
    assert meta["dates"] == ["2026-12-11", "2026-12-12"]
    assert meta["publisher"]["run_id"] == "20261211T080000Z-test"
    assert meta["publisher"]["result"] == "ok"
    assert meta["publisher"]["data_age_seconds"] == 5
    assert meta["freshness"] == {
        "expect_update_every_minutes": EXPECT_UPDATE_EVERY_MINUTES,
        "stale_after_minutes": STALE_AFTER_MINUTES,
    }
    assert VALIDATOR.validate_own("DATA_FEED_META_v2.schema.json", meta) == []
    assert build.daily_bytes.endswith(b"\n") and not build.daily_bytes.endswith(b"\n\n")


def test_meta_reports_run_result_and_age() -> None:
    build = _build(FIXTURES, CTX_AM, result="partial", data_age_seconds=420)
    meta = _meta_of(build)
    assert meta["publisher"]["result"] == "partial"
    assert meta["publisher"]["data_age_seconds"] == 420


def test_tomorrow_ready_after_noon() -> None:
    build = _build(FIXTURES, CTX_PM)
    assert build.daily is not None
    assert build.daily["days"][1]["status"] == "ready"


def test_tomorrow_waiting_dataset_gives_waiting(tmp_path: Path) -> None:
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    payload = json.loads((root / "synthetic-address-waiting.json").read_text(encoding="utf-8"))
    # waiting synthetic is planned/today dated; retarget it to planned/tomorrow 12.12
    payload["slice"] = "tomorrow"
    payload["date"] = "2026-12-12"
    (root / "planned-tomorrow.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["datasets"]["planned/tomorrow"]["sha256"] = sha256_of_dataset(payload)
    manifest["datasets"]["planned/tomorrow"]["status"] = "waiting"
    manifest["datasets"]["planned/tomorrow"]["date"] = "2026-12-12"
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    build = _build(root, CTX_PM)
    assert build.daily is not None
    assert build.daily["days"][1]["status"] == "waiting"
    assert build.daily["days"][1]["localities"] == []


def test_frozen_when_today_invalid_and_stale_on_old_file(tmp_path: Path) -> None:
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["datasets"]["emergency/today"]["sha256"] = "0" * 64
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    frozen = _build(root, CTX_AM, existing=None)
    assert frozen.action == "frozen" and frozen.daily is None
    assert frozen.meta_bytes is None

    valid = _build(FIXTURES, CTX_AM)
    assert valid.daily is not None
    stale_existing = json.loads(json.dumps(valid.daily))
    stale_existing["days"][0]["date"] = "2026-12-10"
    stale = _build(root, CTX_AM, existing=stale_existing)
    assert stale.action == "edited" and stale.daily is not None
    assert stale.daily["status"] == "stale"
    assert stale.daily["days"][0] == {
        "date": "2026-12-11",
        "label": "today",
        "status": "stale",
        "localities": [],
    }


def test_write_and_unchanged_roundtrip(tmp_path: Path) -> None:
    feed_dir = tmp_path / "feed"
    build = _build(FIXTURES, CTX_AM)
    write_feed(feed_dir, build)
    daily_bytes = (feed_dir / "data" / "daily.json").read_bytes()
    meta = json.loads((feed_dir / "data" / "meta.json").read_text(encoding="utf-8"))
    assert meta["daily"]["sha256"] == hashlib.sha256(daily_bytes).hexdigest()

    existing = read_existing_daily(feed_dir)
    assert existing == build.daily
    # Same content, heartbeat still fresh: nothing is rewritten.
    again = _build(
        FIXTURES, CTX_AM, existing=existing, existing_bytes=daily_bytes, existing_meta=meta
    )
    assert again.action == "unchanged"
    assert again.daily_bytes is None and again.meta_bytes is None
    assert serialize_feed(existing) == daily_bytes


def test_heartbeat_updates_meta_when_content_unchanged(tmp_path: Path) -> None:
    feed_dir = tmp_path / "feed"
    build = _build(FIXTURES, CTX_AM)
    write_feed(feed_dir, build)
    daily_bytes = (feed_dir / "data" / "daily.json").read_bytes()
    meta_before = json.loads((feed_dir / "data" / "meta.json").read_text(encoding="utf-8"))

    # Content identical but the previous heartbeat is older than the window.
    stale_meta = dict(meta_before)
    heartbeat_old = CTX_AM.now - timedelta(minutes=FEED_HEARTBEAT_MINUTES + 5)
    stale_meta["generated_at"] = heartbeat_old.isoformat()
    heartbeat = _build(
        FIXTURES,
        CTX_AM_LATER,
        existing=read_existing_daily(feed_dir),
        existing_bytes=daily_bytes,
        existing_meta=stale_meta,
        run_id="later-run",
    )
    assert heartbeat.action == "heartbeat"
    assert heartbeat.daily_bytes is None  # daily.json is not rewritten
    assert heartbeat.daily is not None
    write_feed(feed_dir, heartbeat)
    assert (feed_dir / "data" / "daily.json").read_bytes() == daily_bytes
    meta_after = json.loads((feed_dir / "data" / "meta.json").read_text(encoding="utf-8"))
    assert meta_after["generated_at"] == CTX_AM_LATER.now.isoformat()
    assert meta_after["publisher"]["run_id"] == "later-run"
    assert meta_after["daily"]["sha256"] == hashlib.sha256(daily_bytes).hexdigest()
    assert VALIDATOR.validate_own("DATA_FEED_META_v2.schema.json", meta_after) == []


def test_heartbeat_suppressed_within_window() -> None:
    build = _build(FIXTURES, CTX_AM)
    meta = _meta_of(build)
    again = _build(
        FIXTURES,
        CTX_AM,
        existing=build.daily,
        existing_bytes=build.daily_bytes,
        existing_meta=meta,
    )
    assert again.action == "unchanged"
    assert again.meta_bytes is None


def test_heartbeat_window_leaves_margin_below_stale_threshold() -> None:
    """Worst heartbeat age (window + one run interval) stays under the stale threshold.

    Regression 2026-12-17: with a 60-minute window and hourly runs the heartbeat
    age peaked at ~104 minutes and the watchdog (threshold 90) raised a false
    stale alert during quiet hours.
    """
    assert FEED_HEARTBEAT_MINUTES + EXPECT_UPDATE_EVERY_MINUTES < STALE_AFTER_MINUTES, (
        "heartbeat window plus one run interval must stay below the stale threshold"
    )


def test_runner_feed_only_publishes_and_records_state(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    feed_dir = tmp_path / "feed"
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        state_store=store,
        write_state=True,
        feed_dir=feed_dir,
    )
    assert run.feed_action == "created"
    assert run.display_actions == {"today": "created", "tomorrow": "created"}
    assert run.report["outputs"]["feed"]["created"] == 3
    daily = json.loads((feed_dir / "data" / "daily.json").read_text(encoding="utf-8"))
    assert daily["days"][0]["status"] == "ready"
    assert (feed_dir / "data" / "display" / "today.json").exists()
    assert (feed_dir / "data" / "display" / "tomorrow.json").exists()
    state = store.read()
    records = [m for m in state["materials"] if m.get("material_key") == "feed:daily_contract"]
    assert records and records[0]["channel"] == "feed"
    assert (
        records[0]["content_hash"]
        == hashlib.sha256((feed_dir / "data" / "daily.json").read_bytes()).hexdigest()
    )

    second = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        state_store=store,
        write_state=True,
        feed_dir=feed_dir,
    )
    assert second.feed_action == "unchanged"
    assert second.display_actions == {"today": "unchanged", "tomorrow": "unchanged"}
    assert second.report["outputs"]["feed"]["skipped"] == 3


def test_runner_heartbeat_keeps_daily_bytes(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    feed_dir = tmp_path / "feed"
    run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        state_store=store,
        write_state=True,
        feed_dir=feed_dir,
    )
    daily_before = (feed_dir / "data" / "daily.json").read_bytes()
    heartbeat = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM_LATER,
        mode="feed-only",
        state_store=store,
        write_state=True,
        feed_dir=feed_dir,
    )
    assert heartbeat.feed_action == "heartbeat"
    assert heartbeat.display_actions == {"today": "unchanged", "tomorrow": "unchanged"}
    assert heartbeat.report["outputs"]["feed"]["edited"] == 1
    assert heartbeat.report["outputs"]["feed"]["skipped"] == 2
    assert (feed_dir / "data" / "daily.json").read_bytes() == daily_before
    meta = json.loads((feed_dir / "data" / "meta.json").read_text(encoding="utf-8"))
    assert meta["generated_at"] == CTX_AM_LATER.now.isoformat()


def test_feed_alert_keys_for_unavailable_tomorrow_and_stale_today() -> None:
    """ADR-0005/data-feed: a broken tomorrow and a stale today deserve an alert."""
    from publisher.feed import FeedBuild

    build = FeedBuild(
        action="edited",
        daily={
            "days": [
                {"status": "stale"},
                {"status": "unavailable"},
            ]
        },
    )
    assert feed_alert_keys(build) == ["feed:today_stale", "feed:tomorrow_unavailable"]

    ready = FeedBuild(
        action="edited",
        daily={"days": [{"status": "ready"}, {"status": "waiting"}]},
    )
    assert feed_alert_keys(ready) == []
    assert feed_alert_keys(FeedBuild(action="unchanged")) == []


def test_community_identity_comes_from_profile() -> None:
    """Backlog item 7: no community is hardcoded in the feed builder."""
    snapshot, slices, profile = _snapshot_and_slices(FIXTURES, CTX_AM)
    assert profile is not None
    build = _build(FIXTURES, CTX_AM)
    assert build.daily is not None
    assert build.daily["community"] == {
        "id": profile.community_id,
        "name": profile.community_name,
    }


def test_feed_schema_accepts_another_community() -> None:
    build = _build(
        FIXTURES,
        CTX_AM,
        community_id="UA12345678901234567",
        community_name="Інша міська громада",
    )
    assert build.daily is not None
    assert build.daily["community"]["name"] == "Інша міська громада"
    assert VALIDATOR.validate_own("DATA_FEED_DAILY_v1.schema.json", build.daily) == []


def test_runner_freezes_feed_without_community_profile(tmp_path: Path) -> None:
    """Fail-closed: no profile means no feed (the last good file is kept)."""
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    (root / "community-profile.json").unlink()
    fetcher = FixtureFetcher(root)
    store = FileStateStore(tmp_path / "state.json")
    feed_dir = tmp_path / "feed"
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        state_store=store,
        write_state=True,
        feed_dir=feed_dir,
    )
    assert run.feed_action == "frozen"
    assert "feed:daily_contract" in run.report["frozen_materials"]
    assert not (feed_dir / "data" / "daily.json").exists()


def test_runner_reports_feed_alert_keys_for_unavailable_tomorrow(
    tmp_path: Path, monkeypatch
) -> None:
    """REQ-FEED-003 / INV-FEED-003: the broken-tomorrow signal reaches the report."""
    from publisher import runner as runner_module
    from publisher.feed import FeedBuild

    monkeypatch.setattr(
        runner_module,
        "build_daily",
        lambda **kwargs: FeedBuild(
            action="edited",
            daily={"days": [{"status": "stale"}, {"status": "unavailable"}]},
        ),
    )
    fetcher = FixtureFetcher(FIXTURES)
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        feed_dir=tmp_path / "feed",
    )
    assert "feed:today_stale" in run.report["frozen_materials"]
    assert "feed:tomorrow_unavailable" in run.report["frozen_materials"]
