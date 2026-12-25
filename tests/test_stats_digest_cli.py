"""CLI tests for ``publisher stats-digest`` (flags, fixtures, dry-run, exit codes).

Traceability: REQ-STATS-003, REQ-STATS-004, REQ-STATS-005, INV-STATS-002, INV-STATS-003.

The CLI is exercised through ``publisher.cli.main`` with a frozen clock
(monkeypatched ``publisher.cli.datetime``), a temporary fixture directory in the
``FixtureFetcher`` layout, cleared Telegram/Facebook environment variables and
fake clients swapped in only for the live-run wiring test.  No test uses the
network or a real channel.
"""

from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import publisher.cli as cli
from publisher.canonical import sha256_of_dataset
from publisher.digest_state import load_digest_state
from publisher.stats_digest import period_bounds
from publisher.timectx import KYIV

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WEEKLY_W51 = "2026-W51"
MONTHLY_NOV = "2026-11"
WEEKLY_PATH = "data/archive/stats/weekly/2026-W51.json"
MONTHLY_PATH = "data/archive/stats/monthly/2026-11.json"

_CLOCK: dict[str, datetime | None] = {"now": None}


class _FixedDateTime(datetime):
    """``datetime`` replacement whose ``now(tz)`` returns the frozen test clock."""

    @classmethod
    def now(cls, tz: Any = None) -> Any:
        current = _CLOCK["now"]
        assert isinstance(current, datetime)
        if tz is None:
            return current.replace(tzinfo=None)
        return current.astimezone(tz)


def _freeze(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    _CLOCK["now"] = moment
    monkeypatch.setattr(cli, "datetime", _FixedDateTime)


def _kyiv(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=KYIV)


ENV_NAMES = (
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "TELEGRAM_ADMIN_CHAT_ID",
    "FACEBOOK_ENABLED",
    "FACEBOOK_PAGE_ID",
    "FACEBOOK_PAGE_ACCESS_TOKEN",
    "FACEBOOK_GRAPH_API_VERSION",
    "PUBLISHER_SOURCE_DATA_URL",
)


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


# --------------------------------------------------------------------------- #
# Fakes for the live-run wiring test
# --------------------------------------------------------------------------- #
class FakeTelegramClient:
    def __init__(self) -> None:
        self.photos: list[tuple[bytes, str]] = []
        self.photo_silent: list[bool] = []
        self.messages: list[str] = []

    def send_photo(
        self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
    ) -> str:
        self.photos.append((photo_bytes, caption))
        self.photo_silent.append(disable_notification)
        return f"tg-{len(self.photos)}"

    def send_message(self, text: str) -> str:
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


class FakeFacebookClient:
    def __init__(self) -> None:
        self.uploads: list[bytes] = []
        self.posts: list[tuple[str, list[str]]] = []

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        self.uploads.append(image_bytes)
        return f"photo-{len(self.uploads)}"

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        self.posts.append((message, list(photo_ids)))
        return f"fb-{len(self.posts)}"

    def edit_post(self, post_id: str, message: str) -> None:
        raise AssertionError("published digest posts must never be edited")

    def delete_post(self, post_id: str) -> None:
        raise AssertionError("digest pipeline must not delete posts")


# --------------------------------------------------------------------------- #
# Fixture directory in the FixtureFetcher layout
# --------------------------------------------------------------------------- #
def _load_fixture(name: str) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return payload


def _write_fixture_dir(root: Path, payloads: dict[tuple[str, str], dict[str, Any]]) -> Path:
    """Write manifest.json + flattened ``archive-stats-*.json`` fixtures."""
    root.mkdir(parents=True, exist_ok=True)
    datasets: dict[str, Any] = {}
    for (kind, period), payload in payloads.items():
        repo_path = f"data/archive/stats/{kind}/{period}.json"
        flat_name = repo_path.removeprefix("data/").replace("/", "-")
        (root / flat_name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        datasets[f"stats/{kind}/{period}"] = {
            "path": repo_path,
            "schema_version": "1.0",
            "sha256": sha256_of_dataset(payload),
            "generated_at": "2026-12-22T15:00:00+02:00",
            "date": None,
            "status": str(payload["status"]),
        }
    manifest = {
        "schema_version": "1.0",
        "data_contract": {"major": 1, "minor": 1},
        "generated_at": "2026-12-22T15:00:00+02:00",
        "datasets": datasets,
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return root


def _shift_iso_dates(value: Any, delta: timedelta) -> Any:
    if isinstance(value, dict):
        return {key: _shift_iso_dates(nested, delta) for key, nested in value.items()}
    if isinstance(value, list):
        return [_shift_iso_dates(nested, delta) for nested in value]
    if isinstance(value, str) and len(value) == 10 and value[4] == "-" and value[7] == "-":
        return (date.fromisoformat(value) + delta).isoformat()
    return value


def _weekly_fixture(period: str = WEEKLY_W51, *, broken: bool = False) -> dict[str, Any]:
    """Gate-valid weekly payload for any ISO week (W51 fixture dates shifted)."""
    base_start, _ = period_bounds("weekly", WEEKLY_W51)
    target_start, _ = period_bounds("weekly", period)
    payload: dict[str, Any] = _shift_iso_dates(
        _load_fixture("stats-weekly-2026-W51.json"), target_start - base_start
    )
    payload["iso_week"] = period
    if broken:
        combined = payload["combined"]
        combined["affected_houses_week"] = combined["total_registry_houses"] + 1
    return payload


def _monthly_partial_fixture() -> dict[str, Any]:
    return _load_fixture("stats-monthly-2026-11.json")


# --------------------------------------------------------------------------- #
# Parser surface
# --------------------------------------------------------------------------- #
def test_stats_digest_help_lists_all_flags(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["stats-digest", "--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    for flag in (
        "--kind",
        "--period",
        "--dry-run",
        "--force",
        "--replace",
        "--fixtures",
        "--state-dir",
        "--report-out",
        "--image-out",
    ):
        assert flag in out
    assert "auto" in out and "weekly" in out and "monthly" in out


def test_existing_modes_are_still_registered() -> None:
    args = cli.build_parser().parse_args(
        ["dry-run", "--fixtures", str(FIXTURES), "--state-dir", str(FIXTURES)]
    )
    assert args.command == "dry-run"
    # stats-digest defaults
    digest_args = cli.build_parser().parse_args(["stats-digest"])
    assert digest_args.command == "stats-digest"
    assert digest_args.kind == "auto"
    assert digest_args.period is None
    assert digest_args.dry_run is False
    assert digest_args.force is False
    assert digest_args.replace is False
    assert digest_args.fixtures is None
    assert digest_args.state_dir == Path("state-data")
    assert digest_args.report_out is None
    assert digest_args.image_out is None


# --------------------------------------------------------------------------- #
# Dry-run via CLI
# --------------------------------------------------------------------------- #
def test_cli_dry_run_on_fixtures_writes_report_and_image_but_no_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 23, 10, 0))  # Wednesday: outside weekly window
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("weekly", WEEKLY_W51): _weekly_fixture()}
    )
    state_dir = tmp_path / "state-data"
    report_out = tmp_path / "out" / "dry-report.json"
    image_out = tmp_path / "out" / "card.png"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "weekly",
            "--dry-run",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
            "--report-out",
            str(report_out),
            "--image-out",
            str(image_out),
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "publisher stats-digest" in out
    assert "result=dry_run" in out
    assert f"weekly {WEEKLY_W51}" in out
    assert "state=dry_run" in out

    # No state and no default report in the state directory (only explicit outputs).
    assert not (state_dir / "digest-state.json").exists()
    assert not (state_dir / "stats-digest-report.json").exists()

    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["schema_version"] == 1
    assert report["command"] == "stats-digest"
    assert report["mode"] == "weekly"
    assert report["dry_run"] is True
    assert report["result"] == "dry_run"
    assert report["exit_code"] == 0
    assert len(report["items"]) == 1
    item = report["items"][0]
    assert item["kind"] == "weekly"
    assert item["period"] == WEEKLY_W51
    assert item["state"] == "dry_run"
    assert item["would_publish"] is True
    assert item["gate"]["passed"] is True
    assert item["window"]["open"] is False  # dry-run bypassed the closed window
    assert item["channels"]["telegram"]["state"] == "not_configured"
    assert item["channels"]["facebook"]["state"] == "not_configured"
    assert item["alerts"] == []
    expected_files = [
        image_out.with_name(f"card-{idx}-{slot}.png")
        for idx, slot in enumerate(("summary", "gpv", "outages", "okrugs"), start=1)
    ]
    assert item["image_out"] == str(expected_files[0])
    assert item["image_outs"] == [str(path) for path in expected_files]
    for path in expected_files:
        assert path.exists()
        image_bytes = path.read_bytes()
        assert image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(image_bytes)) as image:
            assert image.width == 1080
            assert image.mode == "RGB"


def test_cli_dry_run_without_explicit_outputs_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 23, 10, 0))
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("weekly", WEEKLY_W51): _weekly_fixture()}
    )
    state_dir = tmp_path / "state-data"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "auto",
            "--period",
            WEEKLY_W51,
            "--force",
            "--replace",
            "--dry-run",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "result=dry_run" in out
    assert f"weekly {WEEKLY_W51}: state=dry_run" in out
    # Dry-run without --report-out/--image-out creates nothing at all.
    assert not state_dir.exists()


def test_cli_dry_run_auto_reports_weekly_and_waiting_monthly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 2, 10, 0))  # expected: W48 + 2026-11 (before deadline)
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures",
        {
            ("weekly", "2026-W48"): _weekly_fixture("2026-W48"),
            ("monthly", MONTHLY_NOV): _monthly_partial_fixture(),
        },
    )
    state_dir = tmp_path / "state-data"
    report_out = tmp_path / "auto-dry-report.json"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "auto",
            "--dry-run",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
            "--report-out",
            str(report_out),
            "--monthly-start-period",
            "2026-11",
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "result=dry_run" in out
    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["mode"] == "auto"
    assert report["result"] == "dry_run"
    items = report["items"]
    assert [(item["kind"], item["period"], item["state"]) for item in items] == [
        ("weekly", "2026-W48", "dry_run"),
        ("monthly", MONTHLY_NOV, "waiting_for_complete_month"),
    ]
    # The partial month never reached rendering and has no alert in dry-run.
    assert items[1]["alerts"] == []
    assert items[1]["gate"]["passed"] is False
    assert not state_dir.exists()


def test_cli_auto_default_skips_month_before_bootstrap_cutoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 2, 10, 0))  # expected: W48 + legacy 2026-11
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures",
        {
            ("weekly", "2026-W48"): _weekly_fixture("2026-W48"),
            ("monthly", MONTHLY_NOV): _monthly_partial_fixture(),
        },
    )
    state_dir = tmp_path / "state-data"
    report_out = tmp_path / "auto-bootstrap-report.json"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "auto",
            "--dry-run",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
            "--report-out",
            str(report_out),
        ]
    )

    assert code == 0
    capsys.readouterr()
    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["monthly_start_period"] == "2026-12"
    assert report["result"] == "dry_run"
    assert [(item["kind"], item["period"], item["state"]) for item in report["items"]] == [
        ("weekly", "2026-W48", "dry_run"),
        ("monthly", MONTHLY_NOV, "skipped_before_bootstrap"),
    ]
    assert report["items"][1]["gate"] is None
    assert report["items"][1]["alerts"] == []
    assert not state_dir.exists()


def test_cli_dry_run_gate_failure_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 23, 10, 0))
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("weekly", WEEKLY_W51): _weekly_fixture(broken=True)}
    )
    state_dir = tmp_path / "state-data"
    report_out = tmp_path / "broken-report.json"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "weekly",
            "--dry-run",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
            "--report-out",
            str(report_out),
        ]
    )

    assert code == 1
    out = capsys.readouterr().out
    assert "result=blocked" in out
    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["result"] == "blocked"
    assert report["exit_code"] == 1
    item = report["items"][0]
    assert item["state"] == "blocked"
    assert item["gate"]["passed"] is False
    assert item["gate"]["reasons"]
    assert report["alerts"][0]["status"] == "would_send"
    assert not state_dir.exists()


def test_cli_invalid_period_returns_one_with_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 23, 10, 0))
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("weekly", WEEKLY_W51): _weekly_fixture()}
    )
    state_dir = tmp_path / "state-data"
    report_out = tmp_path / "invalid-period-report.json"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "weekly",
            "--period",
            "2026-11",
            "--dry-run",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
            "--report-out",
            str(report_out),
        ]
    )

    assert code == 1
    capsys.readouterr()
    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["result"] == "failed"
    assert report["exit_code"] == 1
    assert report["items"][0]["state"] == "failed"
    assert report["items"][0]["reason"]
    assert not state_dir.exists()


# --------------------------------------------------------------------------- #
# Live-run wiring: env clients, default report path, idempotent rerun
# --------------------------------------------------------------------------- #
def test_cli_live_run_builds_clients_from_env_and_publishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 21, 9, 0))  # Monday, W51 window open
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "channel-chat")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "admin-chat")
    monkeypatch.setenv("FACEBOOK_ENABLED", "true")
    monkeypatch.setenv("FACEBOOK_PAGE_ID", "page-123")
    monkeypatch.setenv("FACEBOOK_PAGE_ACCESS_TOKEN", "page-token")

    telegram_clients: list[FakeTelegramClient] = []
    telegram_args: list[tuple[str, str]] = []

    def make_telegram(bot_token: str, chat_id: str, **kwargs: Any) -> FakeTelegramClient:
        telegram_args.append((bot_token, chat_id))
        client = FakeTelegramClient()
        telegram_clients.append(client)
        return client

    facebook_clients: list[FakeFacebookClient] = []
    facebook_args: list[tuple[str, str, Any]] = []

    def make_facebook(page_id: str, access_token: str, **kwargs: Any) -> FakeFacebookClient:
        facebook_args.append((page_id, access_token, kwargs.get("api_version")))
        client = FakeFacebookClient()
        facebook_clients.append(client)
        return client

    monkeypatch.setattr(cli, "RealTelegramClient", make_telegram)
    monkeypatch.setattr(cli, "RealFacebookClient", make_facebook)

    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("weekly", WEEKLY_W51): _weekly_fixture()}
    )
    state_dir = tmp_path / "state-data"
    argv = [
        "stats-digest",
        "--kind",
        "weekly",
        "--fixtures",
        str(fixture_dir),
        "--state-dir",
        str(state_dir),
    ]

    code = cli.main(argv)

    assert code == 0
    out = capsys.readouterr().out
    assert "result=ok" in out
    assert f"weekly {WEEKLY_W51}: state=published" in out
    # Post client (channel chat) + alert client (admin chat), in that order.
    assert telegram_args == [("bot-token", "channel-chat"), ("bot-token", "admin-chat")]
    assert facebook_args == [("page-123", "page-token", "v19.0")]
    post_client, alert_client = telegram_clients
    facebook_client = facebook_clients[0]
    assert len(post_client.photos) == 4 and post_client.messages == []
    assert post_client.photo_silent == [False, True, True, True]
    assert len(facebook_client.uploads) == 4 and len(facebook_client.posts) == 1
    assert facebook_client.posts[0][1] == ["photo-1", "photo-2", "photo-3", "photo-4"]
    assert alert_client.messages == []

    # State written to <state-dir>/digest-state.json; default report next to it.
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["last_weekly"] == WEEKLY_W51
    assert state["publications"][0]["status"] == "published"
    assert state["publications"][0]["telegram"]["remote_id"] == "tg-1"
    assert state["publications"][0]["telegram"]["status"] == "published"
    assert {
        slot: entry["remote_id"]
        for slot, entry in state["publications"][0]["telegram"]["posts"].items()
    } == {"summary": "tg-1", "gpv": "tg-2", "outages": "tg-3", "okrugs": "tg-4"}
    assert state["publications"][0]["facebook"]["remote_id"] == "fb-1"
    report_path = state_dir / "stats-digest-report.json"
    assert report_path.exists()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["result"] == "ok"
    assert report["command"] == "stats-digest"
    assert report["mode"] == "weekly"
    assert report["items"][0]["state"] == "published"

    # Second CLI run the same day: idempotent, no new posts, state unchanged.
    state_file = state_dir / "digest-state.json"
    before = state_file.read_text(encoding="utf-8")
    code2 = cli.main(argv)
    assert code2 == 0
    out2 = capsys.readouterr().out
    assert "result=ok" in out2
    assert "state=already_published" in out2
    assert len(telegram_clients) == 4  # two more clients constructed...
    post_client2 = telegram_clients[2]
    assert post_client2.photos == [] and post_client2.messages == []
    assert len(facebook_clients) == 2
    assert facebook_clients[1].posts == []
    assert state_file.read_text(encoding="utf-8") == before


def test_cli_live_run_without_clients_fails_with_no_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 21, 9, 0))
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("weekly", WEEKLY_W51): _weekly_fixture()}
    )
    state_dir = tmp_path / "state-data"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "weekly",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
        ]
    )

    assert code == 1
    out = capsys.readouterr().out
    assert "result=failed" in out
    assert "state=failed" in out
    report = json.loads((state_dir / "stats-digest-report.json").read_text(encoding="utf-8"))
    assert report["result"] == "failed"
    assert report["exit_code"] == 1
    item = report["items"][0]
    assert item["state"] == "failed"
    assert item["error"] == "no_channels"
    assert not (state_dir / "digest-state.json").exists()


def test_cli_real_run_outside_window_is_skipped_exit_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 23, 10, 0))  # Wednesday after 08:30: closed
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("weekly", WEEKLY_W51): _weekly_fixture()}
    )
    state_dir = tmp_path / "state-data"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "weekly",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "result=skipped" in out
    assert "state=skipped_outside_window" in out
    assert not (state_dir / "digest-state.json").exists()
    report = json.loads((state_dir / "stats-digest-report.json").read_text(encoding="utf-8"))
    assert report["result"] == "skipped"
    assert report["items"][0]["state"] == "skipped_outside_window"


def test_cli_monthly_waiting_exits_zero_without_alerts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 2, 10, 0))  # before 2026-12-08 deadline
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("monthly", MONTHLY_NOV): _monthly_partial_fixture()}
    )
    state_dir = tmp_path / "state-data"

    code = cli.main(
        [
            "stats-digest",
            "--kind",
            "monthly",
            "--fixtures",
            str(fixture_dir),
            "--state-dir",
            str(state_dir),
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "result=waiting_for_complete_month" in out
    assert "state=waiting_for_complete_month" in out
    assert not (state_dir / "digest-state.json").exists()
    report = json.loads((state_dir / "stats-digest-report.json").read_text(encoding="utf-8"))
    assert report["result"] == "waiting_for_complete_month"
    assert report["exit_code"] == 0
    assert report["items"][0]["state"] == "waiting_for_complete_month"
    assert report["items"][0]["alerts"] == []


def test_cli_monthly_overdue_alert_with_admin_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_env(monkeypatch)
    _freeze(monkeypatch, _kyiv(2026, 12, 8, 10, 0))  # on the completion deadline
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot-token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "admin-chat")

    alert_clients: list[FakeTelegramClient] = []

    def make_telegram(bot_token: str, chat_id: str, **kwargs: Any) -> FakeTelegramClient:
        client = FakeTelegramClient()
        alert_clients.append(client)
        return client

    monkeypatch.setattr(cli, "RealTelegramClient", make_telegram)
    fixture_dir = _write_fixture_dir(
        tmp_path / "fixtures", {("monthly", MONTHLY_NOV): _monthly_partial_fixture()}
    )
    state_dir = tmp_path / "state-data"
    argv = [
        "stats-digest",
        "--kind",
        "monthly",
        "--fixtures",
        str(fixture_dir),
        "--state-dir",
        str(state_dir),
    ]

    assert cli.main(argv) == 1
    out = capsys.readouterr().out
    assert "result=blocked" in out
    assert len(alert_clients) == 1  # no channel chat: only the admin alert client
    assert len(alert_clients[0].messages) == 1
    assert MONTHLY_NOV in alert_clients[0].messages[0]
    assert alert_clients[0].photos == []
    state = load_digest_state(state_dir / "digest-state.json")
    assert state["publications"] == []
    assert state["alerts_sent"] == [f"digest:monthly-overdue:{MONTHLY_NOV}"]

    # Second run: still exit 1, but the alert is deduped.
    assert cli.main(argv) == 1
    capsys.readouterr()
    assert len(alert_clients) == 2
    assert alert_clients[1].messages == []
    assert len(load_digest_state(state_dir / "digest-state.json")["alerts_sent"]) == 1
