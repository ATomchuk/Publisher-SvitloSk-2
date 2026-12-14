"""Watchdog tests (TZ sections 8 and 9.2): staleness signal and exit codes."""

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

_TOOL = Path(__file__).resolve().parents[1] / "tools" / "feed_watchdog.py"
_spec = importlib.util.spec_from_file_location("feed_watchdog", _TOOL)
assert _spec is not None and _spec.loader is not None
watchdog: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watchdog)

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def test_parse_latest_run_created() -> None:
    payload = {"workflow_runs": [{"created_at": "2026-12-14T09:25:00Z"}, {"created_at": "x"}]}
    assert watchdog.parse_latest_run_created(payload) == datetime(2026, 12, 14, 9, 25, tzinfo=UTC)
    assert watchdog.parse_latest_run_created({"workflow_runs": []}) is None
    assert watchdog.parse_latest_run_created({"workflow_runs": [{"created_at": "junk"}]}) is None
    assert watchdog.parse_latest_run_created(None) is None


def test_is_stale_threshold_boundary() -> None:
    assert watchdog.is_stale(NOW - timedelta(minutes=90), NOW, 90) is False
    assert watchdog.is_stale(NOW - timedelta(minutes=91), NOW, 90) is True
    assert watchdog.is_stale(NOW - timedelta(minutes=5), NOW, 90) is False


def _fetch(created: datetime):
    def _fetch_runs(repo: str, workflow: str, token: str) -> datetime:
        assert repo == "ATomchuk/Publisher-SvitloSk-2"
        return created

    return _fetch_runs


def test_main_fresh_run_exits_zero_without_alert() -> None:
    sent: list[str] = []
    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2", "--no-notify"],
        fetch_runs=_fetch(NOW - timedelta(minutes=25)),
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        now=NOW,
    )
    assert code == 0
    assert sent == []


def test_main_stale_run_exits_one_and_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")
    sent: list[str] = []

    def _send(bot_token: str, chat_id: str, text: str) -> bool:
        sent.append(text)
        return True

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2"],
        fetch_runs=_fetch(NOW - timedelta(minutes=180)),
        send_telegram_msg=_send,
        now=NOW,
    )
    assert code == 1
    assert len(sent) == 1
    assert "180 хв" in sent[0]
    assert "90 хв" in sent[0]


def test_main_fetch_failure_exits_two() -> None:
    def _boom(repo: str, workflow: str, token: str) -> datetime:
        raise RuntimeError("api down")

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2"],
        fetch_runs=_boom,
        now=NOW,
    )
    assert code == 2


def test_main_missing_repo_exits_two(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert watchdog.main([], fetch_runs=_fetch(NOW), now=NOW) == 2
