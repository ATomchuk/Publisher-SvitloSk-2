"""Orchestrator tests for the stats-digest pipeline: windows, gate and monthly lifecycle.

Traceability: REQ-STATS-003, REQ-STATS-004, REQ-STATS-005, INV-STATS-002, INV-STATS-003.

All runs use a real ``StatsSource`` over an in-memory fetcher (manifest + archive
payloads), fixed ``datetime`` values in Europe/Kyiv, fake Telegram/Facebook/alert
clients and a temporary state directory.  No test touches the network or a real
channel.  Apply/state-machine details are covered in
``tests/test_stats_digest_apply.py``.
"""

from __future__ import annotations

import copy
import io
import json
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from publisher.canonical import sha256_of_dataset
from publisher.digest_state import (
    empty_digest_state,
    ensure_publication,
    load_digest_state,
    write_digest_state,
)
from publisher.errors import SourceUnavailable
from publisher.facebook_client import FacebookApiError, FacebookUnknownOutcome, RealFacebookClient
from publisher.source import MANIFEST_PATH
from publisher.stats_digest import period_bounds
from publisher.stats_digest_runner import (
    DEFAULT_MONTHLY_START_PERIOD,
    DigestRunResult,
    monthly_completion_deadline,
    normalize_monthly_start_period,
    publish_window,
    run_stats_digest,
)
from publisher.stats_source import StatsSource
from publisher.telegram_client import TelegramUnknownOutcome
from publisher.telegram_materials import visible_len
from publisher.timectx import KYIV, iso

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WEEKLY_W51 = "2026-W51"
WEEKLY_W48 = "2026-W48"
MONTHLY_NOV = "2026-11"


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #
class FakeTelegram:
    """Fake Telegram client (also used as the admin alert sink).

    Editing/pinning/deleting a digest post is never allowed, so those methods
    raise ``AssertionError`` and would fail any test that reaches them.
    """

    def __init__(
        self,
        *,
        photo_ids: list[str] | None = None,
        photo_error: Exception | None = None,
        message_error: Exception | None = None,
    ) -> None:
        self._photo_ids = list(photo_ids or [])
        self.photo_error = photo_error
        self.message_error = message_error
        self.photos: list[tuple[bytes, str]] = []
        self.photo_silent: list[bool] = []
        self.messages: list[str] = []

    def send_photo(
        self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
    ) -> str:
        if self.photo_error is not None:
            raise self.photo_error
        self.photos.append((photo_bytes, caption))
        self.photo_silent.append(disable_notification)
        if self._photo_ids:
            return self._photo_ids.pop(0)
        return f"tg-{len(self.photos)}"

    def send_message(self, text: str) -> str:
        if self.message_error is not None:
            raise self.message_error
        self.messages.append(text)
        return f"alert-{len(self.messages)}"

    def edit_message(self, remote_id: str, text: str) -> None:
        raise AssertionError("published digest posts must never be edited")

    def edit_caption(self, remote_id: str, caption: str) -> None:
        raise AssertionError("published digest posts must never be edited")

    def pin_message(self, remote_id: str) -> None:
        raise AssertionError("digest pipeline must not pin posts")

    def delete_message(self, remote_id: str) -> None:
        raise AssertionError("digest pipeline must not delete posts")


class FakeFacebook:
    """Fake Facebook page client; edit/delete fail the test if called."""

    def __init__(
        self,
        *,
        post_ids: list[str] | None = None,
        upload_error: Exception | None = None,
        post_error: Exception | None = None,
    ) -> None:
        self._post_ids = list(post_ids or [])
        self.upload_error = upload_error
        self.post_error = post_error
        self.uploads: list[bytes] = []
        self.posts: list[tuple[str, list[str]]] = []

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        if self.upload_error is not None:
            raise self.upload_error
        self.uploads.append(image_bytes)
        return f"photo-{len(self.uploads)}"

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        if self.post_error is not None:
            raise self.post_error
        self.posts.append((message, list(photo_ids)))
        if self._post_ids:
            return self._post_ids.pop(0)
        return f"fb-{len(self.posts)}"

    def edit_post(self, post_id: str, message: str) -> None:
        raise AssertionError("published digest posts must never be edited")

    def delete_post(self, post_id: str) -> None:
        raise AssertionError("digest pipeline must not delete posts")


# --------------------------------------------------------------------------- #
# In-memory stats source
# --------------------------------------------------------------------------- #
class DictFetcher:
    """In-memory Fetcher that records every requested manifest path."""

    def __init__(self, documents: dict[str, Any]) -> None:
        self.documents = documents
        self.requested: list[str] = []

    def fetch_json(self, path: str) -> Any:
        self.requested.append(path)
        if path not in self.documents:
            raise SourceUnavailable(f"missing fixture {path}")
        return copy.deepcopy(self.documents[path])


def _archive_path(kind: str, period: str) -> str:
    return f"data/archive/stats/{kind}/{period}.json"


def _archive_key(kind: str, period: str) -> str:
    return f"stats/{kind}/{period}"


def make_source(
    payloads: dict[tuple[str, str], dict[str, Any]],
    *,
    bad_sha: tuple[str, str] | None = None,
) -> StatsSource:
    """Build a real StatsSource over an in-memory manifest + archive payloads."""
    documents: dict[str, Any] = {}
    entries: dict[str, Any] = {}
    for (kind, period), payload in payloads.items():
        path = _archive_path(kind, period)
        documents[path] = payload
        sha = "0" * 64 if bad_sha == (kind, period) else sha256_of_dataset(payload)
        entries[_archive_key(kind, period)] = {
            "path": path,
            "schema_version": "1.0",
            "sha256": sha,
            "generated_at": "2026-12-22T15:00:00+02:00",
            "date": None,
            "status": str(payload["status"]),
        }
    documents[MANIFEST_PATH] = {
        "schema_version": "1.0",
        "data_contract": {"major": 1, "minor": 1},
        "generated_at": "2026-12-22T15:00:00+02:00",
        "datasets": entries,
    }
    return StatsSource(DictFetcher(documents))


_BASE_WEEKLY: dict[str, Any] = json.loads(
    (FIXTURES / "stats-weekly-2026-W51.json").read_text(encoding="utf-8")
)
_BASE_MONTHLY: dict[str, Any] = json.loads(
    (FIXTURES / "stats-monthly-2026-11.json").read_text(encoding="utf-8")
)


def _shift_iso_dates(value: Any, delta: timedelta) -> Any:
    """Shift every ISO ``YYYY-MM-DD`` string in a JSON structure by ``delta``."""
    if isinstance(value, dict):
        return {key: _shift_iso_dates(nested, delta) for key, nested in value.items()}
    if isinstance(value, list):
        return [_shift_iso_dates(nested, delta) for nested in value]
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return (date.fromisoformat(value) + delta).isoformat()
    return value


def weekly_payload(
    period: str = WEEKLY_W51,
    *,
    revision: int = 1,
    mutate: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Gate-valid weekly payload for any ISO week (W51 fixture with shifted dates)."""
    base_start, _ = period_bounds("weekly", WEEKLY_W51)
    target_start, _ = period_bounds("weekly", period)
    payload: dict[str, Any] = _shift_iso_dates(
        copy.deepcopy(_BASE_WEEKLY), target_start - base_start
    )
    payload["iso_week"] = period
    payload["revision"] = revision
    if mutate is not None:
        mutate(payload)
    return payload


def monthly_payload(
    *,
    complete: bool = True,
    revision: int = 1,
    mutate: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Monthly 2026-11 payload: the repo fixture (1/30) or a gate-valid full month."""
    payload: dict[str, Any] = copy.deepcopy(_BASE_MONTHLY)
    if complete:
        avg_daily = round(payload["combined"]["avg_hours_per_affected_house"] / 30, 2)
        gpv_daily = round(float(payload["gpv"]["avg_daily_outage_hours"]), 2)
        payload["period"]["covered_days"] = 30
        payload["period"]["missing_days"] = []
        payload["weeks"] = [
            {
                **week,
                "covered_days": week["expected_days"],
                "coverage": "complete",
                "combined_avg_daily_hours_per_affected_house": avg_daily,
                "gpv_avg_daily_outage_hours": gpv_daily,
            }
            for week in payload["weeks"]
        ]
        payload["combined"]["avg_daily_hours_per_affected_house"] = avg_daily
        payload["gpv"]["covered_days"] = 30
    payload["revision"] = revision
    if mutate is not None:
        mutate(payload)
    return payload


def kyiv_dt(
    year: int, month: int, day: int, hour: int, minute: int = 0, second: int = 0
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=KYIV)


def _run(
    *,
    now: datetime,
    source: StatsSource,
    state_dir: Path,
    kind: str = "weekly",
    period: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    replace: bool = False,
    tg: Any = None,
    fb: Any = None,
    alert: Any = None,
    report_out: Path | None = None,
    image_out: Path | None = None,
    monthly_grace_days: int = 7,
    monthly_start_period: str | None = DEFAULT_MONTHLY_START_PERIOD,
) -> DigestRunResult:
    return run_stats_digest(
        kind=kind,
        period=period,
        dry_run=dry_run,
        force=force,
        replace=replace,
        now=now,
        state_dir=state_dir,
        source=source,
        telegram_client=tg,
        facebook_client=fb,
        alert_client=alert,
        report_out=report_out,
        image_out=image_out,
        monthly_grace_days=monthly_grace_days,
        monthly_start_period=monthly_start_period,
    )


def _item(result: DigestRunResult, index: int = 0) -> dict[str, Any]:
    item: dict[str, Any] = result.report["items"][index]
    return item


MON_0900 = kyiv_dt(2026, 12, 21, 9, 0)  # Monday, weekly W51 window open
DEC1_1000 = kyiv_dt(2026, 12, 1, 10, 0)  # Tuesday: W48 weekly + 2026-11 monthly windows open


# --------------------------------------------------------------------------- #
# Weekly publication: window, catch-up, idempotency, report
# --------------------------------------------------------------------------- #
def test_weekly_publish_inside_window_writes_state_and_default_report(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    payload = weekly_payload(WEEKLY_W51)
    tg = FakeTelegram(photo_ids=["tg-1"])
    fb = FakeFacebook(post_ids=["fb-1"])
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): payload}),
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 0
    report = result.report
    assert report["schema_version"] == 1
    assert report["command"] == "stats-digest"
    assert report["result"] == "ok"
    assert report["mode"] == "weekly"
    assert report["requested_period"] is None
    assert report["dry_run"] is False
    assert report["force"] is False
    assert report["replace"] is False
    assert isinstance(report["run_id"], str) and report["run_id"]
    assert report["started_at"] == iso(MON_0900)
    assert report["finished_at"] and report["duration_ms"] >= 0
    assert report["last_weekly"] == WEEKLY_W51
    assert report["last_monthly"] is None
    assert report["alerts"] == []
    assert len(report["items"]) == 1

    item = _item(result)
    assert item["kind"] == "weekly"
    assert item["period"] == WEEKLY_W51
    assert item["state"] == "published"
    assert item["reason"]
    assert item["gate"]["passed"] is True
    assert item["gate"]["expected_period"] == WEEKLY_W51
    assert item["gate"]["reasons"] == []
    assert item["source_sha256"] == sha256_of_dataset(payload)
    assert item["revision"] == 1
    assert item["channels"]["telegram"]["state"] == "published"
    assert item["channels"]["telegram"]["remote_id"] == "tg-1"
    assert item["channels"]["telegram"]["published_at"] == iso(MON_0900)
    assert set(item["channels"]["telegram"]["posts"]) == {
        "summary",
        "gpv",
        "outages",
        "okrugs",
    }
    assert item["channels"]["facebook"] == {
        "state": "published",
        "remote_id": "fb-1",
        "published_at": iso(MON_0900),
    }
    assert item["alerts"] == []
    assert item["window"]["open"] is True
    assert item["window"]["start"] == iso(publish_window("weekly", WEEKLY_W51)[0])
    assert item["post_publish_change"] is None
    assert item["state_changed"] is True
    assert item["image_out"] is None

    # Telegram: 4 dark-graphite photo posts (posts 2-4 silent); Facebook: 4-square carousel.
    assert len(tg.photos) == 4
    assert tg.photo_silent == [False, True, True, True]
    for image_bytes, caption in tg.photos:
        assert image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert caption.strip() and visible_len(caption) <= 1024
    assert tg.messages == []
    assert len(fb.uploads) == 4
    for uploaded in fb.uploads:
        assert uploaded.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(uploaded)) as img:
            assert img.size == (1440, 1440)
    assert len(fb.posts) == 1
    assert fb.posts[0][1] == ["photo-1", "photo-2", "photo-3", "photo-4"]
    assert fb.posts[0][0].strip()
    assert "гпв" not in fb.posts[0][0].lower()
    assert alert.messages == []

    state = load_digest_state(state_dir / "digest-state.json")
    assert state["last_weekly"] == WEEKLY_W51
    assert state["last_monthly"] is None
    assert state["alerts_sent"] == []
    assert len(state["publications"]) == 1
    record = state["publications"][0]
    assert record["kind"] == "weekly"
    assert record["period"] == WEEKLY_W51
    assert record["revision"] == 1
    assert record["source_sha256"] == sha256_of_dataset(payload)
    assert record["status"] == "published"
    assert record["telegram"]["remote_id"] == "tg-1"
    assert record["facebook"]["remote_id"] == "fb-1"
    assert record["first_published_at"] == iso(MON_0900)

    report_path = state_dir / "stats-digest-report.json"
    assert report_path.exists()
    on_disk = json.loads(report_path.read_text(encoding="utf-8"))
    assert on_disk["run_id"] == report["run_id"]
    assert on_disk["result"] == "ok"
    assert on_disk["items"][0]["state"] == "published"


def test_weekly_rerun_is_idempotent_inside_and_outside_window(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    first = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(photo_ids=["tg-1"]),
        fb=FakeFacebook(post_ids=["fb-1"]),
        alert=FakeTelegram(),
    )
    assert first.exit_code == 0
    state_file = state_dir / "digest-state.json"
    before = state_file.read_text(encoding="utf-8")

    # Same day, still inside the catch-up window: no duplicate.
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert2 = FakeTelegram()
    second = _run(
        now=kyiv_dt(2026, 12, 22, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg2,
        fb=fb2,
        alert=alert2,
    )
    assert second.exit_code == 0
    assert second.report["result"] == "ok"
    item = _item(second)
    assert item["state"] == "already_published"
    assert item["channels"]["telegram"]["state"] == "already_published"
    assert item["channels"]["telegram"]["remote_id"] == "tg-1"
    assert item["alerts"] == []
    assert tg2.photos == [] and fb2.posts == [] and alert2.messages == []
    assert state_file.read_text(encoding="utf-8") == before

    # Thursday (outside the window, expected week is still W51): the published
    # period is still evaluated for post-publication changes, but not reposted.
    tg3 = FakeTelegram()
    fb3 = FakeFacebook()
    alert3 = FakeTelegram()
    third = _run(
        now=kyiv_dt(2026, 12, 24, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg3,
        fb=fb3,
        alert=alert3,
    )
    assert third.exit_code == 0
    assert third.report["result"] == "ok"
    item = _item(third)
    assert item["state"] == "already_published"
    assert item["window"]["open"] is False
    assert tg3.photos == [] and fb3.posts == [] and alert3.messages == []
    assert state_file.read_text(encoding="utf-8") == before


def _write_stale_weekly_series_state(state_dir: Path, payload: dict[str, Any]) -> Path:
    """Journal with confirmed Telegram slots but a stale stored series summary."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "digest-state.json"
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind="weekly",
        period=WEEKLY_W51,
        revision=1,
        source_sha256=sha256_of_dataset(payload),
        now_iso=iso(MON_0900),
    )
    posts = {
        slot: {"remote_id": str(101 + index), "published_at": iso(MON_0900)}
        for index, slot in enumerate(("summary", "gpv", "outages", "okrugs"))
    }
    record.update(
        {
            "status": "unknown_outcome",
            "telegram": {
                "status": "unknown_outcome",
                "remote_id": "stale-999",
                "published_at": None,
                "unknown_at": iso(MON_0900),
                "posts": posts,
            },
            "facebook": None,
            "first_published_at": iso(MON_0900),
        }
    )
    write_digest_state(path, state)
    return path


def test_dry_run_stale_series_status_reports_slots_without_writing(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    payload = weekly_payload(WEEKLY_W51)
    state_file = _write_stale_weekly_series_state(state_dir, payload)
    before = state_file.read_bytes()
    tg = FakeTelegram()
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        dry_run=True,
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): payload}),
        tg=tg,
        fb=None,
        alert=alert,
    )

    assert result.exit_code == 0
    assert result.report["result"] == "dry_run"
    assert result.report["last_weekly"] is None
    item = _item(result)
    assert item["state"] == "already_published"
    assert item["would_publish"] is False
    assert item["state_changed"] is False
    assert item["alerts"] == []
    telegram = item["channels"]["telegram"]
    assert telegram["state"] == "already_published"
    assert telegram["remote_id"] == "101"
    assert telegram["published_at"] == iso(MON_0900)
    assert "unknown_at" not in telegram
    assert all(slot["state"] == "already_published" for slot in telegram["posts"].values())
    assert tg.photos == [] and tg.messages == [] and alert.messages == []
    assert state_file.read_bytes() == before


def test_live_stale_series_status_normalizes_and_advances_last_weekly(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    payload = weekly_payload(WEEKLY_W51)
    state_file = _write_stale_weekly_series_state(state_dir, payload)
    tg = FakeTelegram()
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): payload}),
        tg=tg,
        fb=None,
        alert=alert,
    )

    assert result.exit_code == 0
    assert result.report["result"] == "ok"
    assert result.report["last_weekly"] == WEEKLY_W51
    item = _item(result)
    assert item["state"] == "already_published"
    assert item["state_changed"] is True
    assert item["channels"]["telegram"]["state"] == "already_published"
    assert item["channels"]["telegram"]["remote_id"] == "101"
    assert item["channels"]["telegram"]["published_at"] == iso(MON_0900)
    assert tg.photos == [] and tg.messages == [] and alert.messages == []

    state = load_digest_state(state_file)
    assert state["last_weekly"] == WEEKLY_W51
    record = state["publications"][0]
    assert record["status"] == "published"
    assert record["telegram"]["status"] == "published"
    assert record["telegram"]["remote_id"] == "101"
    assert record["telegram"]["published_at"] == iso(MON_0900)
    assert record["telegram"]["unknown_at"] is None
    assert {slot["remote_id"] for slot in record["telegram"]["posts"].values()} == {
        "101",
        "102",
        "103",
        "104",
    }


@pytest.mark.parametrize(
    ("when", "expected_state"),
    [
        (kyiv_dt(2026, 12, 21, 8, 29), "skipped_outside_window"),
        (kyiv_dt(2026, 12, 21, 8, 30), "published"),
        (kyiv_dt(2026, 12, 22, 9, 0), "published"),
        (kyiv_dt(2026, 12, 23, 8, 30), "published"),
        (kyiv_dt(2026, 12, 23, 8, 31), "skipped_outside_window"),
        (kyiv_dt(2026, 12, 24, 10, 0), "skipped_outside_window"),
    ],
)
def test_weekly_window_boundaries_and_catch_up(
    tmp_path: Path, when: datetime, expected_state: str
) -> None:
    """Mon 08:30 - Wed 08:30 Europe/Kyiv, inclusive; no publish outside it."""
    state_dir = tmp_path / "state"
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()
    result = _run(
        now=when,
        kind="weekly",
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)}),
        tg=tg,
        fb=fb,
        alert=alert,
    )

    item = _item(result)
    assert item["kind"] == "weekly"
    assert item["period"] == WEEKLY_W51
    assert item["state"] == expected_state
    assert result.exit_code == 0
    if expected_state == "published":
        assert result.report["result"] == "ok"
        assert item["gate"]["passed"] is True
        assert item["window"]["open"] is True
        assert len(tg.photos) == 4 and len(fb.posts) == 1 and alert.messages == []
        assert (state_dir / "digest-state.json").exists()
    else:
        assert result.report["result"] == "skipped"
        assert item["gate"] is None
        assert item["source_sha256"] is None
        assert item["window"]["open"] is False
        assert tg.photos == [] and fb.posts == [] and alert.messages == []
        assert not (state_dir / "digest-state.json").exists()


def test_dry_run_bypasses_window_without_side_effects_and_writes_explicit_outputs(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=kyiv_dt(2026, 12, 24, 10, 0),  # outside the window
        kind="weekly",
        dry_run=True,
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 0
    report = result.report
    assert report["result"] == "dry_run"
    assert report["dry_run"] is True
    item = _item(result)
    assert item["state"] == "dry_run"
    assert item["would_publish"] is True
    assert item["window"]["open"] is False
    assert item["gate"]["passed"] is True
    assert item["channels"]["telegram"]["state"] == "dry_run"
    assert item["channels"]["facebook"]["state"] == "dry_run"
    assert item["alerts"] == []
    assert tg.photos == [] and tg.messages == []
    assert fb.uploads == [] and fb.posts == []
    assert alert.messages == []
    assert not (state_dir / "digest-state.json").exists()
    # Dry-run must not write the default report either.
    assert not (state_dir / "stats-digest-report.json").exists()

    # Explicit --report-out and --image-out are the only writes a dry-run may do.
    report_out = tmp_path / "out" / "dry-report.json"
    image_out = tmp_path / "out" / "card.png"
    result2 = _run(
        now=kyiv_dt(2026, 12, 24, 10, 0),
        kind="weekly",
        dry_run=True,
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeTelegram(),
        report_out=report_out,
        image_out=image_out,
    )
    assert result2.exit_code == 0
    on_disk = json.loads(report_out.read_text(encoding="utf-8"))
    assert on_disk["result"] == "dry_run"
    assert on_disk["items"][0]["state"] == "dry_run"
    expected_files = [
        image_out.with_name(f"card-{idx}-{slot}.png")
        for idx, slot in enumerate(("summary", "gpv", "outages", "okrugs"), start=1)
    ]
    assert on_disk["items"][0]["image_out"] == str(expected_files[0])
    assert on_disk["items"][0]["image_outs"] == [str(path) for path in expected_files]
    for path in expected_files:
        assert path.exists()
        image_bytes = path.read_bytes()
        assert image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(image_bytes)) as image:
            assert image.width == 1080
            assert image.mode == "RGB"
    assert not (state_dir / "digest-state.json").exists()


def test_dry_run_with_directory_image_out_uses_kind_period_name(tmp_path: Path) -> None:
    image_dir = tmp_path / "images"
    state_dir = tmp_path / "state"
    result = _run(
        now=MON_0900,
        kind="weekly",
        dry_run=True,
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)}),
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeTelegram(),
        report_out=tmp_path / "report.json",
        image_out=image_dir,
    )
    assert result.exit_code == 0
    expected = [
        image_dir / f"weekly-{WEEKLY_W51}-{idx}-{slot}.png"
        for idx, slot in enumerate(("summary", "gpv", "outages", "okrugs"), start=1)
    ]
    for target in expected:
        assert target.exists()
        assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert _item(result)["image_out"] == str(expected[0])
    assert _item(result)["image_outs"] == [str(path) for path in expected]


def test_dry_run_on_already_published_period_reports_and_writes_nothing(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    first = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(photo_ids=["tg-1"]),
        fb=FakeFacebook(post_ids=["fb-1"]),
        alert=FakeTelegram(),
    )
    assert first.exit_code == 0
    state_file = state_dir / "digest-state.json"
    before = state_file.read_text(encoding="utf-8")
    report_out = tmp_path / "dry-report.json"

    result = _run(
        now=kyiv_dt(2026, 12, 24, 10, 0),
        kind="weekly",
        dry_run=True,
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeTelegram(),
        report_out=report_out,
    )

    assert result.exit_code == 0
    assert result.report["result"] == "dry_run"
    item = _item(result)
    assert item["state"] == "already_published"
    assert item["channels"]["telegram"]["remote_id"] == "tg-1"
    assert item["would_publish"] is False
    assert state_file.read_text(encoding="utf-8") == before
    assert report_out.exists()


def test_force_bypasses_window_but_never_the_gate(tmp_path: Path) -> None:
    outside = kyiv_dt(2026, 12, 24, 10, 0)

    # --force on a valid source outside the window: publishes.
    state_dir = tmp_path / "force-ok"
    tg = FakeTelegram()
    ok = _run(
        now=outside,
        kind="weekly",
        force=True,
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)}),
        tg=tg,
        fb=FakeFacebook(),
        alert=FakeTelegram(),
    )
    assert ok.exit_code == 0
    assert ok.report["force"] is True
    assert _item(ok)["state"] == "published"
    assert _item(ok)["window"]["open"] is False
    assert len(tg.photos) == 4

    # Broken invariant: --force and --dry-run never bypass the gate.
    def break_invariant(payload: dict[str, Any]) -> None:
        combined = payload["combined"]
        combined["affected_houses_week"] = combined["total_registry_houses"] + 1

    bad = weekly_payload(WEEKLY_W51, mutate=break_invariant)

    gated_dir = tmp_path / "force-gate"
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert2 = FakeTelegram()
    blocked = _run(
        now=outside,
        kind="weekly",
        force=True,
        state_dir=gated_dir,
        source=make_source({("weekly", WEEKLY_W51): bad}),
        tg=tg2,
        fb=fb2,
        alert=alert2,
    )
    assert blocked.exit_code == 1
    assert blocked.report["result"] == "blocked"
    item = _item(blocked)
    assert item["state"] == "blocked"
    assert item["gate"]["passed"] is False
    assert item["gate"]["reasons"]
    assert "affected_houses_week" in " ".join(item["gate"]["reasons"])
    assert item["reason"].startswith("quality gate failed")
    assert tg2.photos == [] and fb2.posts == [] and tg2.messages == []
    assert len(alert2.messages) == 1
    state = load_digest_state(gated_dir / "digest-state.json")
    assert state["publications"] == []
    assert state["last_weekly"] is None
    assert state["alerts_sent"] == [f"digest:gate:weekly:{WEEKLY_W51}:{sha256_of_dataset(bad)}"]

    # Same failing source again: the alert is deduped, still blocked.
    alert3 = FakeTelegram()
    blocked_again = _run(
        now=outside,
        kind="weekly",
        force=True,
        state_dir=gated_dir,
        source=make_source({("weekly", WEEKLY_W51): bad}),
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert3,
    )
    assert blocked_again.exit_code == 1
    assert blocked_again.report["result"] == "blocked"
    assert alert3.messages == []
    assert blocked_again.report["alerts"][0]["status"] == "deduped"
    assert len(load_digest_state(gated_dir / "digest-state.json")["alerts_sent"]) == 1

    # Dry-run + force on the broken source: still blocked, alert only "would_send".
    dry_dir = tmp_path / "dry-gate"
    alert4 = FakeTelegram()
    dry_report = tmp_path / "dry-gate-report.json"
    dry_blocked = _run(
        now=outside,
        kind="weekly",
        force=True,
        dry_run=True,
        state_dir=dry_dir,
        source=make_source({("weekly", WEEKLY_W51): bad}),
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert4,
        report_out=dry_report,
    )
    assert dry_blocked.exit_code == 1
    assert dry_blocked.report["result"] == "blocked"
    assert _item(dry_blocked)["state"] == "blocked"
    assert dry_blocked.report["alerts"][0]["status"] == "would_send"
    assert alert4.messages == []
    assert not (dry_dir / "digest-state.json").exists()
    assert json.loads(dry_report.read_text(encoding="utf-8"))["result"] == "blocked"


def test_weekly_missing_source_alerts_once_without_publication(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source({})  # no stats entries at all
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 1
    assert result.report["result"] == "blocked"
    item = _item(result)
    assert item["state"] == "blocked"
    assert item["gate"]["passed"] is False
    assert any("missing_in_manifest" in reason for reason in item["gate"]["reasons"])
    assert item["source_sha256"] is None
    assert tg.photos == [] and fb.posts == []
    assert len(alert.messages) == 1
    assert f"weekly {WEEKLY_W51}" in alert.messages[0]
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["publications"] == []
    assert state["alerts_sent"] == [f"digest:gate:weekly:{WEEKLY_W51}:nosha"]
    assert item["alerts"][0]["status"] == "sent"

    alert2 = FakeTelegram()
    again = _run(
        now=kyiv_dt(2026, 12, 21, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert2,
    )
    assert again.exit_code == 1
    assert alert2.messages == []
    assert again.report["alerts"][0]["status"] == "deduped"
    assert len(load_digest_state(state_dir / "digest-state.json")["alerts_sent"]) == 1


# --------------------------------------------------------------------------- #
# Monthly lifecycle: waiting, deadline, full-month publication
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("monthly_state", ["partial", "missing"])
def test_monthly_waiting_before_deadline_no_alert_daily_retry(
    tmp_path: Path, monthly_state: str
) -> None:
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    payloads: dict[tuple[str, str], dict[str, Any]] = {}
    if monthly_state == "partial":
        payloads[("monthly", MONTHLY_NOV)] = monthly_payload(complete=False)
    source = make_source(payloads)

    # Window open (day 1), after the window (day 4) and right before the deadline.
    for when in (
        kyiv_dt(2026, 12, 1, 10, 0),
        kyiv_dt(2026, 12, 2, 10, 0),
        kyiv_dt(2026, 12, 4, 10, 0),
        kyiv_dt(2026, 12, 7, 23, 59),
    ):
        tg = FakeTelegram()
        fb = FakeFacebook()
        alert = FakeTelegram()
        result = _run(
            now=when,
            kind="monthly",
            state_dir=state_dir,
            source=source,
            tg=tg,
            fb=fb,
            alert=alert,
        )
        assert result.exit_code == 0, (when, result.report)
        assert result.report["result"] == "waiting_for_complete_month"
        assert result.report["last_monthly"] is None
        item = _item(result)
        assert item["kind"] == "monthly"
        assert item["period"] == MONTHLY_NOV
        assert item["state"] == "waiting_for_complete_month"
        assert "deadline" in item["reason"] and "2026-12-08" in item["reason"]
        assert item["gate"]["passed"] is False
        assert item["alerts"] == []
        assert tg.photos == [] and tg.messages == []
        assert fb.uploads == [] and fb.posts == []
        assert alert.messages == []
        assert item["window"]["deadline"] == "2026-12-08"
        # Waiting must not write a journal or a publication record.
        assert not state_file.exists()


def test_monthly_overdue_after_deadline_alerts_once(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    source = make_source({("monthly", MONTHLY_NOV): monthly_payload(complete=False)})
    alert = FakeTelegram()
    tg = FakeTelegram()
    fb = FakeFacebook()

    # Exactly at the deadline date (2026-12-08 00:00 Kyiv) the month is overdue.
    result = _run(
        now=kyiv_dt(2026, 12, 8, 0, 0),
        kind="monthly",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 1
    assert result.report["result"] == "blocked"
    item = _item(result)
    assert item["state"] == "blocked"
    assert "deadline" in item["reason"] and "2026-12-08" in item["reason"]
    assert item["gate"]["passed"] is False
    assert tg.photos == [] and fb.posts == []
    assert len(alert.messages) == 1
    assert MONTHLY_NOV in alert.messages[0]
    state = load_digest_state(state_file)
    assert state["publications"] == []
    assert state["last_monthly"] is None
    assert state["alerts_sent"] == [f"digest:monthly-overdue:{MONTHLY_NOV}"]
    assert item["alerts"][0]["status"] == "sent"

    # Next daily runs stay blocked but never alert again for the same month.
    for when in (kyiv_dt(2026, 12, 8, 10, 0), kyiv_dt(2026, 12, 10, 10, 0)):
        alert2 = FakeTelegram()
        again = _run(
            now=when,
            kind="monthly",
            state_dir=state_dir,
            source=source,
            tg=FakeTelegram(),
            fb=FakeFacebook(),
            alert=alert2,
        )
        assert again.exit_code == 1
        assert again.report["result"] == "blocked"
        assert alert2.messages == []
        assert again.report["alerts"][0]["status"] == "deduped"
        assert len(load_digest_state(state_file)["alerts_sent"]) == 1
        assert load_digest_state(state_file)["publications"] == []


def test_monthly_overdue_alert_is_not_lost_when_state_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the journal cannot be written, the run reports failed (not a clean block)."""
    import publisher.stats_digest_runner as runner_module

    state_dir = tmp_path / "state"
    source = make_source({("monthly", MONTHLY_NOV): monthly_payload(complete=False)})
    alert = FakeTelegram()

    def broken_write(state: dict[str, Any], state_path: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(runner_module, "write_digest_state", broken_write)
    result = _run(
        now=kyiv_dt(2026, 12, 8, 10, 0),
        kind="monthly",
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert,
    )
    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "failed"
    assert "state_write" in (item["error"] or "")
    assert len(alert.messages) == 1
    assert not (state_dir / "digest-state.json").exists()


def test_monthly_missing_source_integrity_error_alerts_before_deadline(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source(
        {("monthly", MONTHLY_NOV): monthly_payload(complete=False)},
        bad_sha=("monthly", MONTHLY_NOV),
    )
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=kyiv_dt(2026, 12, 2, 10, 0),  # inside the window, before the deadline
        kind="monthly",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    # Integrity errors are not "waiting": they alert immediately and block.
    assert result.exit_code == 1
    assert result.report["result"] == "blocked"
    item = _item(result)
    assert item["state"] == "blocked"
    assert item["gate"]["passed"] is False
    assert any("sha_mismatch" in reason for reason in item["gate"]["reasons"])
    assert item["source_sha256"] is None
    assert tg.photos == [] and fb.posts == []
    assert len(alert.messages) == 1
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["publications"] == []
    assert state["alerts_sent"] == [f"digest:gate:monthly:{MONTHLY_NOV}:nosha"]

    alert2 = FakeTelegram()
    again = _run(
        now=kyiv_dt(2026, 12, 2, 11, 0),
        kind="monthly",
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert2,
    )
    assert again.exit_code == 1
    assert alert2.messages == []
    assert len(load_digest_state(state_dir / "digest-state.json")["alerts_sent"]) == 1


@pytest.mark.parametrize(
    "when",
    [
        kyiv_dt(2026, 12, 1, 10, 0),  # inside the monthly window
        kyiv_dt(2026, 12, 2, 10, 0),  # inside the monthly window
        kyiv_dt(2026, 12, 4, 10, 0),  # after the window, before the deadline (catch-up)
        kyiv_dt(2026, 12, 9, 10, 0),  # complete, published late as catch-up
    ],
)
def test_monthly_complete_full_month_publishes_and_reruns_idempotently(
    tmp_path: Path, when: datetime
) -> None:
    state_dir = tmp_path / "state"
    payload = monthly_payload(complete=True)
    source = make_source({("monthly", MONTHLY_NOV): payload})
    tg = FakeTelegram(photo_ids=["tg-m1", "tg-m2", "tg-m3", "tg-m4"])
    fb = FakeFacebook(post_ids=["fb-m"])
    alert = FakeTelegram()

    result = _run(
        now=when,
        kind="monthly",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 0, result.report
    assert result.report["result"] == "ok"
    assert result.report["last_monthly"] == MONTHLY_NOV
    assert result.report["last_weekly"] is None
    item = _item(result)
    assert item["kind"] == "monthly"
    assert item["period"] == MONTHLY_NOV
    assert item["state"] == "published"
    assert item["gate"]["passed"] is True
    assert item["source_sha256"] == sha256_of_dataset(payload)
    assert item["revision"] == 1
    assert len(tg.photos) == 4 and len(fb.posts) == 1 and alert.messages == []
    assert tg.photo_silent == [False, True, True, True]
    assert fb.posts[0][1] == ["photo-1", "photo-2", "photo-3", "photo-4"]
    assert "гпв" not in fb.posts[0][0].lower()
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["last_monthly"] == MONTHLY_NOV
    assert len(state["publications"]) == 1
    record = state["publications"][0]
    assert record["kind"] == "monthly"
    assert record["period"] == MONTHLY_NOV
    assert record["revision"] == 1
    assert record["status"] == "published"
    assert record["telegram"]["remote_id"] == "tg-m1"
    assert set(record["telegram"]["posts"]) == {"summary", "gpv", "outages", "okrugs"}
    assert record["facebook"]["remote_id"] == "fb-m"

    # Same day, later: no duplicate posts, no state rewrite.
    state_file = state_dir / "digest-state.json"
    before = state_file.read_text(encoding="utf-8")
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert2 = FakeTelegram()
    rerun = _run(
        now=when.replace(hour=12),
        kind="monthly",
        state_dir=state_dir,
        source=source,
        tg=tg2,
        fb=fb2,
        alert=alert2,
    )
    assert rerun.exit_code == 0
    assert rerun.report["items"][0]["state"] == "already_published"
    assert tg2.photos == [] and fb2.posts == [] and alert2.messages == []
    assert state_file.read_text(encoding="utf-8") == before


def test_monthly_grace_days_is_configurable(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source({("monthly", MONTHLY_NOV): monthly_payload(complete=False)})

    # Default deadline would be 2026-12-08; with grace=10 it is 2026-12-11.
    waiting = _run(
        now=kyiv_dt(2026, 12, 8, 10, 0),
        kind="monthly",
        monthly_grace_days=10,
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeTelegram(),
    )
    assert waiting.exit_code == 0
    assert waiting.report["result"] == "waiting_for_complete_month"
    assert waiting.report["monthly_grace_days"] == 10
    assert _item(waiting)["window"]["deadline"] == "2026-12-11"
    assert not (state_dir / "digest-state.json").exists()

    alert = FakeTelegram()
    overdue = _run(
        now=kyiv_dt(2026, 12, 11, 0, 0),
        kind="monthly",
        monthly_grace_days=10,
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert,
    )
    assert overdue.exit_code == 1
    assert overdue.report["result"] == "blocked"
    assert len(alert.messages) == 1


def test_monthly_deadline_and_window_helpers() -> None:
    assert monthly_completion_deadline(MONTHLY_NOV) == date(2026, 12, 8)
    assert monthly_completion_deadline(MONTHLY_NOV, 0) == date(2026, 12, 1)
    assert monthly_completion_deadline("2026-12") == date(2027, 1, 8)
    start, end = publish_window("monthly", "2026-11")
    assert iso(start) == "2026-12-01T09:30:00+02:00"
    assert iso(end) == "2026-12-03T09:30:00+02:00"
    wstart, wend = publish_window("weekly", "2026-W51")
    assert iso(wstart) == "2026-12-21T08:30:00+02:00"
    assert iso(wend) == "2026-12-23T08:30:00+02:00"


def test_monthly_legacy_single_post_record_stays_already_published(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    payload = monthly_payload(complete=True)
    sha = sha256_of_dataset(payload)
    state_file = state_dir / "digest-state.json"
    legacy_state = {
        "schema_version": 1,
        "last_weekly": None,
        "last_monthly": MONTHLY_NOV,
        "alerts_sent": [],
        "publications": [
            {
                "kind": "monthly",
                "period": MONTHLY_NOV,
                "revision": 1,
                "source_sha256": sha,
                "status": "published",
                "first_published_at": "2026-12-01T10:00:00+02:00",
                "telegram": {"remote_id": "2478", "published_at": "2026-12-01T10:00:00+02:00"},
                "facebook": {"remote_id": "fb-legacy", "published_at": "2026-12-01T10:00:00+02:00"},
                "previous_remote_ids": [],
                "post_publish_changes": [],
            }
        ],
    }
    state_file.write_text(json.dumps(legacy_state, ensure_ascii=False, indent=2), encoding="utf-8")
    before = state_file.read_text(encoding="utf-8")

    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()
    result = _run(
        now=kyiv_dt(2026, 12, 2, 10, 0),
        kind="monthly",
        state_dir=state_dir,
        source=make_source({("monthly", MONTHLY_NOV): payload}),
        tg=tg,
        fb=fb,
        alert=alert,
    )
    assert result.exit_code == 0
    assert _item(result)["state"] == "already_published"
    assert tg.photos == [] and fb.posts == [] and alert.messages == []
    assert state_file.read_text(encoding="utf-8") == before


def test_monthly_dry_run_writes_four_series_images(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    image_dir = tmp_path / "out"
    payload = monthly_payload(complete=True)
    result = _run(
        now=kyiv_dt(2026, 12, 1, 10, 0),
        kind="monthly",
        dry_run=True,
        image_out=image_dir,
        state_dir=state_dir,
        source=make_source({("monthly", MONTHLY_NOV): payload}),
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeTelegram(),
    )
    assert result.exit_code == 0
    expected = [
        image_dir / f"monthly-{MONTHLY_NOV}-{idx}-{slot}.png"
        for idx, slot in enumerate(("summary", "gpv", "outages", "okrugs"), start=1)
    ]
    assert _item(result)["image_outs"] == [str(path) for path in expected]
    assert all(path.is_file() and path.stat().st_size > 0 for path in expected)


# --------------------------------------------------------------------------- #
# Auto selection
# --------------------------------------------------------------------------- #
def test_auto_publishes_weekly_and_monthly_when_both_are_ready(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    weekly = weekly_payload(WEEKLY_W48)
    monthly = monthly_payload(complete=True)
    source = make_source({("weekly", WEEKLY_W48): weekly, ("monthly", MONTHLY_NOV): monthly})
    tg = FakeTelegram(
        photo_ids=["tg-w1", "tg-w2", "tg-w3", "tg-w4", "tg-m1", "tg-m2", "tg-m3", "tg-m4"]
    )
    fb = FakeFacebook(post_ids=["fb-w", "fb-m"])
    alert = FakeTelegram()

    result = _run(
        now=DEC1_1000,  # Tuesday Dec 1: W48 catch-up + monthly day-1 window both open
        kind="auto",
        monthly_start_period=None,  # exercise the pre-cutoff generic auto algorithm
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 0
    report = result.report
    assert report["result"] == "ok"
    assert report["mode"] == "auto"
    assert report["requested_period"] is None
    items = report["items"]
    assert [item["kind"] for item in items] == ["weekly", "monthly"]
    assert [item["period"] for item in items] == [WEEKLY_W48, MONTHLY_NOV]
    assert [item["state"] for item in items] == ["published", "published"]
    assert all(item["gate"]["passed"] for item in items)
    assert all(item["window"]["open"] for item in items)
    assert len(tg.photos) == 8 and len(fb.posts) == 2
    assert tg.photo_silent == [False, True, True, True, False, True, True, True]
    assert tg.photos[0][1] != tg.photos[4][1]
    assert fb.posts[0][0] != fb.posts[1][0]
    assert len(fb.posts[0][1]) == 4 and len(fb.posts[1][1]) == 4
    assert alert.messages == []

    state = load_digest_state(state_dir / "digest-state.json")
    assert state["last_weekly"] == WEEKLY_W48
    assert state["last_monthly"] == MONTHLY_NOV
    assert [(record["kind"], record["period"]) for record in state["publications"]] == [
        ("weekly", WEEKLY_W48),
        ("monthly", MONTHLY_NOV),
    ]


def test_auto_publishes_weekly_and_waits_for_partial_month(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source(
        {
            ("weekly", WEEKLY_W48): weekly_payload(WEEKLY_W48),
            ("monthly", MONTHLY_NOV): monthly_payload(complete=False),
        }
    )
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=DEC1_1000,
        kind="auto",
        monthly_start_period=None,
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 0
    assert result.report["result"] == "ok"  # weekly was published
    items = result.report["items"]
    assert [(item["kind"], item["state"]) for item in items] == [
        ("weekly", "published"),
        ("monthly", "waiting_for_complete_month"),
    ]
    assert len(tg.photos) == 4 and len(fb.posts) == 1 and alert.messages == []
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["last_weekly"] == WEEKLY_W48
    assert state["last_monthly"] is None
    assert [record["kind"] for record in state["publications"]] == ["weekly"]


def test_auto_skips_weekly_after_window_while_monthly_waits(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source(
        {
            ("weekly", WEEKLY_W48): weekly_payload(WEEKLY_W48),
            ("monthly", MONTHLY_NOV): monthly_payload(complete=False),
        }
    )
    # Wednesday Dec 2 10:00: W48 weekly window closed at 08:30; monthly window open.
    when = kyiv_dt(2026, 12, 2, 10, 0)
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=when,
        kind="auto",
        monthly_start_period=None,
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 0
    assert result.report["result"] == "waiting_for_complete_month"
    items = result.report["items"]
    assert [(item["kind"], item["state"]) for item in items] == [
        ("weekly", "skipped_outside_window"),
        ("monthly", "waiting_for_complete_month"),
    ]
    assert items[0]["gate"] is None
    assert items[0]["window"]["open"] is False
    assert items[1]["gate"]["passed"] is False
    assert tg.photos == [] and fb.posts == [] and alert.messages == []
    assert not (state_dir / "digest-state.json").exists()

    # kind=weekly alone on the same day evaluates only the (closed) weekly window.
    weekly_only = _run(
        now=when,
        kind="weekly",
        state_dir=tmp_path / "state-weekly",
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeTelegram(),
    )
    assert weekly_only.exit_code == 0
    assert weekly_only.report["result"] == "skipped"
    assert len(weekly_only.report["items"]) == 1
    assert weekly_only.report["items"][0]["state"] == "skipped_outside_window"


def test_auto_skips_month_before_bootstrap_cutoff_without_fetch_or_alert(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    # Deliberately no monthly payload in the source: a fetch would produce a
    # missing-source alert, while the cutoff must skip before fetching.
    source = make_source({("weekly", WEEKLY_W48): weekly_payload(WEEKLY_W48)})
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=DEC1_1000,
        kind="auto",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
        monthly_start_period="2026-12",
    )

    assert result.exit_code == 0
    assert result.report["result"] == "ok"
    assert result.report["monthly_start_period"] == "2026-12"
    assert [(item["kind"], item["period"], item["state"]) for item in result.report["items"]] == [
        ("weekly", WEEKLY_W48, "published"),
        ("monthly", MONTHLY_NOV, "skipped_before_bootstrap"),
    ]
    assert result.report["items"][1]["gate"] is None
    assert result.report["items"][1]["alerts"] == []
    assert alert.messages == []
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["last_weekly"] == WEEKLY_W48
    assert state["last_monthly"] is None
    assert [record["kind"] for record in state["publications"]] == ["weekly"]


def test_auto_month_at_or_after_bootstrap_cutoff_is_evaluated(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source(
        {
            ("weekly", WEEKLY_W48): weekly_payload(WEEKLY_W48),
            ("monthly", MONTHLY_NOV): monthly_payload(complete=True),
        }
    )
    tg = FakeTelegram()
    fb = FakeFacebook()

    result = _run(
        now=DEC1_1000,
        kind="auto",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        monthly_start_period="2026-11",  # cutoff is inclusive: 2026-11 is evaluated
    )

    assert result.exit_code == 0
    assert [(item["kind"], item["state"]) for item in result.report["items"]] == [
        ("weekly", "published"),
        ("monthly", "published"),
    ]
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["last_monthly"] == MONTHLY_NOV


def test_explicit_monthly_period_ignores_bootstrap_cutoff(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    source = make_source({("monthly", MONTHLY_NOV): monthly_payload(complete=True)})
    result = _run(
        now=DEC1_1000,
        kind="monthly",
        period=MONTHLY_NOV,
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        monthly_start_period="2026-12",
    )
    assert result.exit_code == 0
    assert result.report["items"][0]["state"] == "published"


def test_invalid_bootstrap_cutoff_fails_without_touching_state(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    result = _run(
        now=DEC1_1000,
        kind="auto",
        state_dir=state_dir,
        source=make_source({}),
        monthly_start_period="not-a-month",
    )
    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    assert result.report["items"][0]["state"] == "failed"
    assert "invalid monthly start period" in result.report["items"][0]["reason"]
    assert not (state_dir / "digest-state.json").exists()
    assert normalize_monthly_start_period("") is None
    assert normalize_monthly_start_period(" 2026-12 ") == "2026-12"


# --------------------------------------------------------------------------- #
# Explicit --period, invalid input
# --------------------------------------------------------------------------- #
def test_explicit_period_is_window_gated_unless_force_and_infers_kind(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    outside = kyiv_dt(2026, 12, 24, 10, 0)

    # Explicit --period outside its window: skipped, even though a manual period
    # is requested; source is not fetched and nothing is written.
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()
    skipped = _run(
        now=outside,
        kind="auto",
        period=WEEKLY_W51,
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )
    assert skipped.exit_code == 0
    assert skipped.report["result"] == "skipped"
    assert skipped.report["requested_period"] == WEEKLY_W51
    item = _item(skipped)
    assert item["kind"] == "weekly"  # inferred from the period id
    assert item["state"] == "skipped_outside_window"
    assert tg.photos == [] and fb.posts == [] and alert.messages == []
    assert not state_file.exists()

    # --force bypasses the window for the manual period.
    tg2 = FakeTelegram()
    forced = _run(
        now=outside,
        kind="auto",
        period=WEEKLY_W51,
        force=True,
        state_dir=state_dir,
        source=source,
        tg=tg2,
        fb=FakeFacebook(),
        alert=FakeTelegram(),
    )
    assert forced.exit_code == 0
    assert forced.report["result"] == "ok"
    assert forced.report["mode"] == "auto"
    assert forced.report["requested_period"] == WEEKLY_W51
    assert _item(forced)["state"] == "published"
    assert len(tg2.photos) == 4

    # Explicit period outside the window is skipped even when a published record
    # exists: change observation outside the window is an auto-only behaviour.
    changed_source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51, revision=2)})
    alert3 = FakeTelegram()
    skipped_again = _run(
        now=outside,
        kind="auto",
        period=WEEKLY_W51,
        state_dir=state_dir,
        source=changed_source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert3,
    )
    assert skipped_again.exit_code == 0
    assert _item(skipped_again)["state"] == "skipped_outside_window"
    assert alert3.messages == []


@pytest.mark.parametrize(
    ("kind", "period"),
    [
        ("auto", "2026-13"),
        ("auto", "2026-W99"),
        ("auto", "not-a-period"),
        ("weekly", "2026-11"),
        ("monthly", "2026-W51"),
        ("bogus", None),
    ],
)
def test_invalid_kind_or_period_fails_without_touching_state(
    tmp_path: Path, kind: str, period: str | None
) -> None:
    state_dir = tmp_path / "state"
    result = _run(
        now=MON_0900,
        kind=kind,
        period=period,
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)}),
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeTelegram(),
    )
    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "failed"
    assert item["reason"]
    assert not (state_dir / "digest-state.json").exists()


# --------------------------------------------------------------------------- #
# Post-publication changes and --replace (orchestrator level)
# --------------------------------------------------------------------------- #
def test_post_publish_change_outside_window_then_explicit_replace(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    v1 = weekly_payload(WEEKLY_W51, revision=1)
    v2 = weekly_payload(WEEKLY_W51, revision=2)
    sha_v1 = sha256_of_dataset(v1)
    sha_v2 = sha256_of_dataset(v2)
    assert sha_v1 != sha_v2
    source_v1 = make_source({("weekly", WEEKLY_W51): v1})
    source_v2 = make_source({("weekly", WEEKLY_W51): v2})

    first = _run(
        now=kyiv_dt(2026, 12, 22, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source_v1,
        tg=FakeTelegram(photo_ids=["tg-1"]),
        fb=FakeFacebook(post_ids=["fb-1"]),
        alert=FakeTelegram(),
    )
    assert first.exit_code == 0
    assert _item(first)["state"] == "published"

    # Thursday Dec 24: outside the publish window; expected week is still W51,
    # and the already-published period is monitored for source changes.
    observed_at = kyiv_dt(2026, 12, 24, 10, 0)
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert2 = FakeTelegram()
    change = _run(
        now=observed_at,
        kind="weekly",
        state_dir=state_dir,
        source=source_v2,
        tg=tg2,
        fb=fb2,
        alert=alert2,
    )
    assert change.exit_code == 0
    assert change.report["result"] == "ok"
    item = _item(change)
    assert item["state"] == "post_publish_change"
    assert item["window"]["open"] is False
    assert item["source_sha256"] == sha_v2
    assert item["revision"] == 2
    assert item["post_publish_change"] == {
        "revision": 2,
        "source_sha256": sha_v2,
        "observed_at": iso(observed_at),
        "alerted": True,
    }
    # No post was edited, deleted or created; only the admin alert was sent.
    assert tg2.photos == [] and tg2.messages == []
    assert fb2.uploads == [] and fb2.posts == []
    assert len(alert2.messages) == 1
    assert "rev 1 -&gt; 2" in alert2.messages[0]
    state = load_digest_state(state_file)
    record = state["publications"][0]
    assert record["revision"] == 1 and record["source_sha256"] == sha_v1
    assert record["telegram"]["remote_id"] == "tg-1"
    assert record["telegram"]["status"] == "published"
    assert record["facebook"] == {
        "remote_id": "fb-1",
        "published_at": iso(kyiv_dt(2026, 12, 22, 10, 0)),
    }
    assert record["post_publish_changes"] == [
        {"revision": 2, "source_sha256": sha_v2, "observed_at": iso(observed_at), "alerted": True}
    ]
    assert len(state["alerts_sent"]) == 1
    assert state["alerts_sent"][0].startswith("digest:post-publish-change:")

    # Observing the same changed revision again: deduped alert, no state rewrite.
    before = state_file.read_text(encoding="utf-8")
    alert3 = FakeTelegram()
    again = _run(
        now=observed_at,
        kind="weekly",
        state_dir=state_dir,
        source=source_v2,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert3,
    )
    assert again.exit_code == 0
    assert _item(again)["state"] == "post_publish_change"
    assert _item(again)["alerts"][0]["status"] == "deduped"
    assert alert3.messages == []
    assert state_file.read_text(encoding="utf-8") == before

    # Explicit --replace: NEW posts; old ids preserved; no edit of the old post.
    tg4 = FakeTelegram(photo_ids=["tg-r1", "tg-r2", "tg-r3", "tg-r4"])
    fb4 = FakeFacebook(post_ids=["fb-2"])
    alert4 = FakeTelegram()
    replaced = _run(
        now=observed_at,
        kind="weekly",
        replace=True,
        state_dir=state_dir,
        source=source_v2,
        tg=tg4,
        fb=fb4,
        alert=alert4,
    )
    assert replaced.exit_code == 0
    assert replaced.report["result"] == "ok"
    item = _item(replaced)
    assert item["state"] == "replaced"
    assert item["post_publish_change"] is None
    assert item["revision"] == 2 and item["source_sha256"] == sha_v2
    assert len(tg4.photos) == 4 and len(fb4.posts) == 1
    assert alert4.messages == []
    state = load_digest_state(state_file)
    record = state["publications"][0]
    assert record["revision"] == 2
    assert record["source_sha256"] == sha_v2
    assert record["status"] == "published"
    assert record["telegram"]["remote_id"] == "tg-r1"
    assert record["facebook"]["remote_id"] == "fb-2"
    assert record["previous_remote_ids"] == [
        {
            "revision": 1,
            "telegram": {
                "summary": "tg-1",
                "gpv": "tg-2",
                "outages": "tg-3",
                "okrugs": "tg-4",
            },
            "facebook": "fb-1",
        }
    ]
    assert record["post_publish_changes"] == []
    assert len(state["alerts_sent"]) == 1  # the change alert stays deduped

    # --replace on the unchanged source is a no-op.
    tg5 = FakeTelegram()
    fb5 = FakeFacebook()
    alert5 = FakeTelegram()
    noop = _run(
        now=observed_at,
        kind="weekly",
        replace=True,
        state_dir=state_dir,
        source=source_v2,
        tg=tg5,
        fb=fb5,
        alert=alert5,
    )
    assert noop.exit_code == 0
    assert _item(noop)["state"] == "already_published"
    assert tg5.photos == [] and fb5.posts == [] and alert5.messages == []


# --------------------------------------------------------------------------- #
# Channel failures / unknown outcomes through the runner
# --------------------------------------------------------------------------- #
def test_partial_channel_failure_catches_up_only_missing_channel(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    tg = FakeTelegram(photo_ids=["tg-1"])
    fb_bad = FakeFacebook(post_error=FacebookApiError(190, "invalid token", http_status=400))
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb_bad,
        alert=alert,
    )
    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "partial"
    assert item["channels"]["telegram"]["state"] == "published"
    assert item["channels"]["facebook"]["state"] == "failed"
    assert len(tg.photos) == 4 and len(fb_bad.uploads) == 4 and fb_bad.posts == []
    assert len(alert.messages) == 1
    assert "facebook" in alert.messages[0]
    state = load_digest_state(state_file)
    record = state["publications"][0]
    assert record["status"] == "partial"
    assert record["telegram"]["remote_id"] == "tg-1"
    assert record["facebook"] is None
    assert state["last_weekly"] is None
    assert len(state["alerts_sent"]) == 1

    # Next run: only Facebook is retried; Telegram is never repeated.
    tg2 = FakeTelegram()
    fb2 = FakeFacebook(post_ids=["fb-2"])
    alert2 = FakeTelegram()
    caught_up = _run(
        now=kyiv_dt(2026, 12, 21, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg2,
        fb=fb2,
        alert=alert2,
    )
    assert caught_up.exit_code == 0
    assert caught_up.report["result"] == "ok"
    assert _item(caught_up)["state"] == "published"
    assert tg2.photos == []
    assert len(fb2.uploads) == 4 and len(fb2.posts) == 1
    assert alert2.messages == []
    state = load_digest_state(state_file)
    record = state["publications"][0]
    assert record["status"] == "published"
    assert record["telegram"]["remote_id"] == "tg-1"
    assert record["facebook"]["remote_id"] == "fb-2"
    assert state["last_weekly"] == WEEKLY_W51

    # And then a pure no-op.
    tg3 = FakeTelegram()
    fb3 = FakeFacebook()
    alert3 = FakeTelegram()
    noop = _run(
        now=kyiv_dt(2026, 12, 21, 11, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg3,
        fb=fb3,
        alert=alert3,
    )
    assert noop.exit_code == 0
    assert _item(noop)["state"] == "already_published"
    assert tg3.photos == [] and fb3.posts == [] and alert3.messages == []


def test_unknown_outcome_is_recorded_not_resent_and_alerts_once(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    tg_bad = FakeTelegram(photo_error=TelegramUnknownOutcome("timeout after sendPhoto"))
    fb = FakeFacebook(post_ids=["fb-1"])
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg_bad,
        fb=fb,
        alert=alert,
    )
    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "unknown_outcome"
    assert item["channels"]["telegram"]["state"] == "unknown_outcome"
    assert item["channels"]["telegram"]["remote_id"] is None
    assert item["channels"]["facebook"]["state"] == "published"
    assert tg_bad.photos == [] and len(fb.posts) == 1
    assert len(alert.messages) == 1
    assert "telegram" in alert.messages[0]
    state = load_digest_state(state_file)
    record = state["publications"][0]
    assert record["status"] == "unknown_outcome"
    assert record["telegram"]["status"] == "unknown_outcome"
    assert record["telegram"]["remote_id"] is None
    assert record["telegram"]["unknown_at"] == iso(MON_0900)
    assert record["telegram"]["posts"]["summary"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": iso(MON_0900),
    }
    assert record["facebook"]["remote_id"] == "fb-1"
    assert state["last_weekly"] is None
    assert any("unknown-outcome" in key for key in state["alerts_sent"])

    # Next run: neither channel is resent, the alert is deduped, exit stays 1.
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert2 = FakeTelegram()
    again = _run(
        now=kyiv_dt(2026, 12, 21, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg2,
        fb=fb2,
        alert=alert2,
    )
    assert again.exit_code == 1
    assert again.report["result"] == "failed"
    assert _item(again)["state"] == "unknown_outcome"
    assert _item(again)["alerts"][0]["status"] == "deduped"
    assert tg2.photos == [] and fb2.posts == [] and alert2.messages == []
    assert load_digest_state(state_file)["last_weekly"] is None


def test_facebook_upload_timeout_retries_and_create_post_timeout_is_unknown(tmp_path: Path) -> None:
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})

    # 1. Timeout on unpublished photo upload: no feed post created -> retryable failed/partial.
    up_dir = tmp_path / "state-upload"
    tg_up = FakeTelegram(photo_ids=["tg-1"])
    fb_up_bad = FakeFacebook(
        upload_error=FacebookApiError(1, "upload 503", http_status=503, is_transient=True)
    )
    alert_up = FakeTelegram()
    res_up = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=up_dir,
        source=source,
        tg=tg_up,
        fb=fb_up_bad,
        alert=alert_up,
    )
    assert res_up.exit_code == 1
    item_up = _item(res_up)
    assert item_up["state"] == "partial"
    assert item_up["channels"]["telegram"]["state"] == "published"
    assert item_up["channels"]["facebook"]["state"] == "failed"
    record_up = load_digest_state(up_dir / "digest-state.json")["publications"][0]
    assert record_up["status"] == "partial"
    assert record_up["facebook"] is None
    assert len(alert_up.messages) == 1

    # 2. Timeout on create_post: post may already exist -> unknown_outcome, never resent.
    state_dir = tmp_path / "state-post"
    tg = FakeTelegram(photo_ids=["tg-1"])
    fb_bad = FakeFacebook(post_error=FacebookUnknownOutcome("create_post timeout"))
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb_bad,
        alert=alert,
    )
    assert result.exit_code == 1
    item = _item(result)
    assert item["state"] == "unknown_outcome"
    assert item["channels"]["telegram"]["state"] == "published"
    assert item["channels"]["facebook"]["state"] == "unknown_outcome"
    record = load_digest_state(state_dir / "digest-state.json")["publications"][0]
    assert record["status"] == "unknown_outcome"
    assert record["facebook"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": iso(MON_0900),
    }
    assert len(alert.messages) == 1

    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    again = _run(
        now=kyiv_dt(2026, 12, 21, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg2,
        fb=fb2,
        alert=FakeTelegram(),
    )
    assert again.exit_code == 1
    assert tg2.photos == [] and fb2.uploads == [] and fb2.posts == []


class _GraphResponse:
    def __init__(self, body: dict[str, Any], status_code: int = 200) -> None:
        self._body = body
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._body


class _GraphSession:
    """Minimal Graph session: four photo uploads, then a 500 on /feed."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def post(self, url: str, **kwargs: Any) -> _GraphResponse:
        self.calls.append(url)
        if url.endswith("/photos"):
            return _GraphResponse({"id": f"photo-{sum('/photos' in c for c in self.calls)}"})
        if url.endswith("/feed"):
            return _GraphResponse({"error": {"code": 2, "message": "temporary server error"}}, 500)
        raise AssertionError(f"unexpected Graph call: {url}")


def test_runner_ambiguous_create_post_500_is_unknown_and_never_retried(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    session = _GraphSession()
    fb = RealFacebookClient(
        "111",
        "tok",
        session=session,  # type: ignore[arg-type]
        min_interval_s=0,
        sleeper=lambda _seconds: None,
    )
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=None,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "unknown_outcome"
    assert item["channels"]["facebook"]["state"] == "unknown_outcome"
    assert sum(url.endswith("/photos") for url in session.calls) == 4
    assert sum(url.endswith("/feed") for url in session.calls) == 1  # no blind retry
    assert len(alert.messages) == 1
    assert item["alerts"][0]["category"] == "unknown_outcome"
    assert item["alerts"][0]["status"] == "sent"

    state = load_digest_state(state_file)
    assert state["last_weekly"] is None
    record = state["publications"][0]
    assert record["status"] == "unknown_outcome"
    assert record["facebook"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": iso(MON_0900),
    }
    assert any("unknown-outcome" in key for key in state["alerts_sent"])

    # Next run must not upload the photos again or call create_post; alert deduped.
    second_session = _GraphSession()
    fb2 = RealFacebookClient(
        "111",
        "tok",
        session=second_session,  # type: ignore[arg-type]
        min_interval_s=0,
        sleeper=lambda _seconds: None,
    )
    alert2 = FakeTelegram()
    again = _run(
        now=kyiv_dt(2026, 12, 21, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=None,
        fb=fb2,
        alert=alert2,
    )
    assert again.exit_code == 1
    assert _item(again)["state"] == "unknown_outcome"
    assert second_session.calls == []
    assert alert2.messages == []
    assert _item(again)["alerts"][0]["status"] == "deduped"


def _write_unresolved_in_flight_state(state_dir: Path, payload: dict[str, Any]) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "digest-state.json"
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind="weekly",
        period=WEEKLY_W51,
        revision=1,
        source_sha256=sha256_of_dataset(payload),
        now_iso=iso(MON_0900),
    )
    record.update(
        {
            "status": "partial",
            "telegram": None,
            "facebook": None,
            "first_published_at": None,
            "in_flight": {
                "channel": "telegram",
                "slot": None,
                "started_at": iso(MON_0900),
                "run_id": "crashed-run",
                "revision": 1,
                "source_sha256": sha256_of_dataset(payload),
            },
        }
    )
    write_digest_state(path, state)
    return path


def test_unresolved_in_flight_recovers_before_window_and_fetch(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    payload = weekly_payload(WEEKLY_W51)
    state_file = _write_unresolved_in_flight_state(state_dir, payload)
    before = state_file.read_bytes()
    tg = FakeTelegram()
    alert = FakeTelegram()

    # Thursday: weekly window closed, and the source is missing entirely.
    result = _run(
        now=kyiv_dt(2026, 12, 24, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=make_source({}),
        tg=tg,
        fb=None,
        alert=alert,
    )

    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "unknown_outcome"
    assert item["channels"]["telegram"]["state"] == "unknown_outcome"
    assert item["channels"]["telegram"]["remote_id"] is None
    assert item["state_changed"] is True
    assert item["alerts"][0]["category"] == "unknown_outcome"
    assert item["alerts"][0]["status"] == "sent"
    assert tg.photos == [] and tg.messages == []
    assert len(alert.messages) == 1
    assert "telegram" in alert.messages[0]
    assert state_file.read_bytes() != before

    state = load_digest_state(state_file)
    assert state["last_weekly"] is None
    record = state["publications"][0]
    assert "in_flight" not in record
    assert record["status"] == "unknown_outcome"
    assert record["telegram"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": iso(kyiv_dt(2026, 12, 24, 10, 0)),
    }
    assert any("unknown-outcome" in key for key in state["alerts_sent"])

    # A second run is also never allowed to send; the alert is deduped.
    tg2 = FakeTelegram()
    alert2 = FakeTelegram()
    again = _run(
        now=kyiv_dt(2026, 12, 24, 10, 5),
        kind="weekly",
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): payload}),
        tg=tg2,
        fb=None,
        alert=alert2,
    )
    assert again.exit_code == 1
    assert _item(again)["state"] == "unknown_outcome"
    assert tg2.photos == [] and tg2.messages == [] and alert2.messages == []
    assert _item(again)["alerts"][0]["status"] == "deduped"


def test_unresolved_in_flight_dry_run_reports_would_send_without_writing(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    payload = weekly_payload(WEEKLY_W51)
    state_file = _write_unresolved_in_flight_state(state_dir, payload)
    before = state_file.read_bytes()
    tg = FakeTelegram()
    alert = FakeTelegram()

    result = _run(
        now=kyiv_dt(2026, 12, 24, 10, 0),
        kind="weekly",
        dry_run=True,
        state_dir=state_dir,
        source=make_source({}),
        tg=tg,
        fb=None,
        alert=alert,
    )

    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "unknown_outcome"
    assert item["would_publish"] is False
    assert item["state_changed"] is False
    assert item["channels"]["telegram"]["state"] == "unknown_outcome"
    assert item["alerts"][0]["category"] == "unknown_outcome"
    assert item["alerts"][0]["status"] == "would_send"
    assert tg.photos == [] and tg.messages == [] and alert.messages == []
    assert state_file.read_bytes() == before


# --------------------------------------------------------------------------- #
# Fail-closed: corrupt state, materials failure
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "corrupt_content",
    ["not json at all", json.dumps({"schema_version": 1})],
)
def test_corrupt_state_fails_closed(tmp_path: Path, corrupt_content: str) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    state_file = state_dir / "digest-state.json"
    state_file.write_text(corrupt_content, encoding="utf-8")
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)}),
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "failed"
    assert "state" in (item["reason"] or "")
    # Fail closed: no posts, no alert resend loop dedup (key cannot be stored),
    # the corrupt journal is left untouched for the operator.
    assert tg.photos == [] and fb.posts == []
    assert len(alert.messages) == 1
    assert result.report["alerts"][0]["category"] == "state_corrupt"
    assert state_file.read_text(encoding="utf-8") == corrupt_content
    report_on_disk = json.loads(
        (state_dir / "stats-digest-report.json").read_text(encoding="utf-8")
    )
    assert report_on_disk["result"] == "failed"

    # Dry-run of a corrupt journal: failed, alert only "would_send", no writes.
    dry_dir = tmp_path / "dry-state"
    dry_dir.mkdir()
    dry_file = dry_dir / "digest-state.json"
    dry_file.write_text(corrupt_content, encoding="utf-8")
    dry_alert = FakeTelegram()
    dry_report = tmp_path / "dry-corrupt-report.json"
    dry = _run(
        now=MON_0900,
        kind="weekly",
        dry_run=True,
        state_dir=dry_dir,
        source=make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)}),
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=dry_alert,
        report_out=dry_report,
    )
    assert dry.exit_code == 1
    assert dry.report["result"] == "failed"
    assert dry.report["alerts"][0]["status"] == "would_send"
    assert dry_alert.messages == []
    assert dry_file.read_text(encoding="utf-8") == corrupt_content
    assert not (dry_dir / "stats-digest-report.json").exists()
    assert dry_report.exists()


def test_materials_failure_fails_closed_and_alerts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import publisher.stats_digest_runner as runner_module

    def boom(kind: str, period: str, payload: dict[str, Any]) -> Any:
        raise ValueError("renderer refused this payload")

    monkeypatch.setattr(runner_module, "_build_materials", boom)
    state_dir = tmp_path / "state"
    state_file = state_dir / "digest-state.json"
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    item = _item(result)
    assert item["state"] == "failed"
    assert "renderer refused this payload" in (item["error"] or "")
    assert tg.photos == [] and fb.posts == []
    assert len(alert.messages) == 1
    assert result.report["alerts"][0]["category"] == "materials_error"
    state = load_digest_state(state_file)
    assert state["publications"] == []
    assert len(state["alerts_sent"]) == 1
    assert state["alerts_sent"][0].startswith("digest:materials-error:")

    alert2 = FakeTelegram()
    again = _run(
        now=kyiv_dt(2026, 12, 21, 10, 0),
        kind="weekly",
        state_dir=state_dir,
        source=source,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert2,
    )
    assert again.exit_code == 1
    assert alert2.messages == []
    assert again.report["alerts"][0]["status"] == "deduped"
    assert len(load_digest_state(state_file)["alerts_sent"]) == 1


def test_state_dir_unwritable_reports_failure(tmp_path: Path) -> None:
    """A state directory that is actually a file cannot be used: fail closed."""
    blocker = tmp_path / "state-file"
    blocker.write_text("i am a file, not a directory", encoding="utf-8")
    source = make_source({("weekly", WEEKLY_W51): weekly_payload(WEEKLY_W51)})
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeTelegram()

    result = _run(
        now=MON_0900,
        kind="weekly",
        state_dir=blocker,
        source=source,
        tg=tg,
        fb=fb,
        alert=alert,
    )
    assert result.exit_code == 1
    assert result.report["result"] == "failed"
    assert tg.photos == [] and fb.posts == []
    assert blocker.read_text(encoding="utf-8") == "i am a file, not a directory"
