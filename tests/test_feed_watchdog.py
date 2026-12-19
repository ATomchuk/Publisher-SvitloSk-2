"""Data feed freshness watchdog tests (ADR-0005): meta age and run result.

Traceability: INV-FEED-001, REQ-FEED-007, REQ-OPS-003, REQ-OPS-007
"""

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

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def _meta(
    generated_at: datetime,
    *,
    result: str = "ok",
    stale_after: int = 90,
) -> dict:
    return {
        "schema_version": 2,
        "generated_at": generated_at.isoformat(),
        "dates": ["2026-12-15", "2026-12-16"],
        "daily": {
            "path": "data/daily.json",
            "sha256": "0" * 64,
            "bytes": 10,
            "schema_version": 1,
        },
        "publisher": {"run_id": "20261215T100000Z-test", "result": result, "data_age_seconds": 5},
        "freshness": {
            "expect_update_every_minutes": 60,
            "stale_after_minutes": stale_after,
        },
    }


def test_parse_generated_at() -> None:
    parsed = watchdog.parse_generated_at({"generated_at": "2026-12-15T10:00:00+02:00"})
    assert parsed == datetime(2026, 12, 15, 8, 0, tzinfo=UTC)
    assert watchdog.parse_generated_at({}) is None
    assert watchdog.parse_generated_at({"generated_at": "junk"}) is None
    assert watchdog.parse_generated_at({"generated_at": None}) is None
    assert watchdog.parse_generated_at(None) is None


def test_evaluate_fresh_meta() -> None:
    stale, reasons = watchdog.evaluate(_meta(NOW - timedelta(minutes=10)), NOW)
    assert stale is False
    assert reasons == []


def test_evaluate_stale_meta_uses_freshness_block() -> None:
    stale, reasons = watchdog.evaluate(_meta(NOW - timedelta(minutes=100)), NOW)
    assert stale is True
    assert reasons


def test_evaluate_respects_meta_threshold() -> None:
    stale, _ = watchdog.evaluate(
        _meta(NOW - timedelta(minutes=50), stale_after=30),
        NOW,
    )
    assert stale is True
    fresh, _ = watchdog.evaluate(_meta(NOW - timedelta(minutes=50), stale_after=120), NOW)
    assert fresh is False


def test_evaluate_source_data_age_and_failed_result() -> None:
    meta = _meta(NOW - timedelta(minutes=5), result="failed")
    stale, reasons = watchdog.evaluate(meta, NOW)
    assert stale is True
    assert any("failed" in reason for reason in reasons)


def test_main_fresh_meta_exits_zero_without_alert() -> None:
    sent: list[str] = []
    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2", "--no-notify"],
        fetch_meta_payload=lambda url: _meta(NOW - timedelta(minutes=5)),
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        now=NOW,
    )
    assert code == 0
    assert sent == []


def test_main_stale_meta_exits_one_and_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")
    sent: list[str] = []

    def _send(bot_token: str, chat_id: str, text: str) -> bool:
        sent.append(text)
        return True

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2"],
        fetch_meta_payload=lambda url: _meta(NOW - timedelta(minutes=120)),
        send_telegram_msg=_send,
        now=NOW,
    )
    assert code == 1
    assert len(sent) == 1
    assert "120" in sent[0]
    assert "90" in sent[0]


def test_main_fetch_failure_exits_two() -> None:
    def _boom(url: str) -> dict:
        raise RuntimeError("network down")

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2"],
        fetch_meta_payload=_boom,
        now=NOW,
    )
    assert code == 2


def test_main_missing_repo_exits_two(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert watchdog.main([], fetch_meta_payload=lambda url: _meta(NOW), now=NOW) == 2
