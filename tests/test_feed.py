"""Data feed builder tests (TZ section 4.2, phase 1 step 4)."""

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

from publisher.canonical import sha256_of_dataset
from publisher.feed import build_daily, read_existing_daily, serialize_feed, write_feed
from publisher.model import parse_address_slice, parse_profile
from publisher.runner import run_core
from publisher.source import FixtureFetcher, SourceClient
from publisher.state import FileStateStore
from publisher.timectx import KYIV, RunContext
from publisher.validation import SchemaValidator

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CTX_AM = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))
CTX_PM = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))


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


def _build(root: Path, ctx: RunContext, existing=None):
    snapshot, slices, profile = _snapshot_and_slices(root, ctx)
    return build_daily(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=ctx,
        existing_daily=existing,
    )


def test_build_before_noon_tomorrow_waiting() -> None:
    build = _build(FIXTURES, CTX_AM)
    assert build.action == "created" and build.daily is not None
    daily = build.daily
    assert daily["status"] == "ok"
    assert daily["days"][0]["status"] == "ready"
    assert daily["days"][1]["status"] == "waiting"
    assert daily["days"][1]["localities"] == []
    validator = SchemaValidator()
    assert validator.validate_own("DATA_FEED_DAILY_v1.schema.json", daily) == []
    events = [e for loc in daily["days"][0]["localities"] for e in loc["events"]]
    assert events and all(e["id"].startswith(("em-", "pl-")) for e in events)
    assert all(isinstance(s, str) for e in events for s in e["streets"])
    meta = json.loads(build.meta_bytes.decode("utf-8"))
    assert meta["sha256"] == hashlib.sha256(build.daily_bytes).hexdigest()
    assert meta["dates"] == ["2026-12-11", "2026-12-12"]
    assert validator.validate_own("DATA_FEED_META_v1.schema.json", meta) == []
    assert build.daily_bytes.endswith(b"\n") and not build.daily_bytes.endswith(b"\n\n")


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
    assert meta["sha256"] == hashlib.sha256(daily_bytes).hexdigest()

    existing = read_existing_daily(feed_dir)
    assert existing == build.daily
    again = _build(FIXTURES, CTX_AM, existing=existing)
    assert again.action == "unchanged"
    assert serialize_feed(existing) == daily_bytes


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
    assert run.report["outputs"]["feed"]["created"] == 1
    daily = json.loads((feed_dir / "data" / "daily.json").read_text(encoding="utf-8"))
    assert daily["days"][0]["status"] == "ready"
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
    assert second.report["outputs"]["feed"]["skipped"] == 1
