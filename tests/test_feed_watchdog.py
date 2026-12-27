"""Data feed freshness watchdog tests (ADR-0005): meta age and run result.

Traceability: INV-FEED-001, REQ-FEED-007, REQ-OPS-003, REQ-OPS-007
"""

import importlib.util
import io
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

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
    data_age_seconds: int = 5,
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
        "publisher": {
            "run_id": "20261215T100000Z-test",
            "result": result,
            "data_age_seconds": data_age_seconds,
        },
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


def test_evaluate_stale_source_data_age() -> None:
    stale, reasons = watchdog.evaluate(
        _meta(NOW - timedelta(minutes=5), data_age_seconds=361 * 60),
        NOW,
    )
    assert stale is True
    assert any("парсера" in reason for reason in reasons)

    fresh, fresh_reasons = watchdog.evaluate(
        _meta(NOW - timedelta(minutes=5), data_age_seconds=120 * 60),
        NOW,
    )
    assert fresh is False
    assert fresh_reasons == []

    disabled, disabled_reasons = watchdog.evaluate(
        _meta(NOW - timedelta(minutes=5), data_age_seconds=999 * 60),
        NOW,
        max_data_age_minutes=0,
    )
    assert disabled is False
    assert disabled_reasons == []


def test_main_fetch_failure_exits_two_and_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")
    sent: list[str] = []

    def _boom(url: str) -> dict:
        raise RuntimeError("secret-url-details")

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2"],
        fetch_meta_payload=_boom,
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        now=NOW,
    )
    assert code == 2
    assert len(sent) == 1
    assert "meta.json" in sent[0]
    assert "secret-url-details" not in sent[0]


def test_main_invalid_generated_at_exits_two_and_notifies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")
    sent: list[str] = []

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2"],
        fetch_meta_payload=lambda url: {},
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        now=NOW,
    )
    assert code == 2
    assert len(sent) == 1
    assert "generated_at" in sent[0]


def test_main_dedup_suppresses_repeat_alert_when_previous_run_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
    sent: list[str] = []

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2", "--dedup-workflow", "watchdog.yml"],
        fetch_meta_payload=lambda url: _meta(NOW - timedelta(minutes=120)),
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        check_previous_failed=lambda *_: True,
        now=NOW,
    )
    assert code == 1
    assert sent == []

    code_no_dedup = watchdog.main(
        [
            "--repo",
            "ATomchuk/Publisher-SvitloSk-2",
            "--dedup-workflow",
            "watchdog.yml",
            "--no-dedup",
        ],
        fetch_meta_payload=lambda url: _meta(NOW - timedelta(minutes=120)),
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        check_previous_failed=lambda *_: True,
        now=NOW,
    )
    assert code_no_dedup == 1
    assert len(sent) == 1


def test_main_dedup_sends_alert_when_previous_run_succeeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
    sent: list[str] = []

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2", "--dedup-workflow", "watchdog.yml"],
        fetch_meta_payload=lambda url: _meta(NOW - timedelta(minutes=120)),
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        check_previous_failed=lambda *_: False,
        now=NOW,
    )
    assert code == 1
    assert len(sent) == 1


def test_main_dedup_suppresses_repeat_alert_on_exit_two(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
    sent: list[str] = []

    def _boom(url: str) -> dict:
        raise RuntimeError("network down")

    code = watchdog.main(
        ["--repo", "ATomchuk/Publisher-SvitloSk-2", "--dedup-workflow", "watchdog.yml"],
        fetch_meta_payload=_boom,
        send_telegram_msg=lambda *args: sent.append(args[2]) or True,
        check_previous_failed=lambda *_: True,
        now=NOW,
    )
    assert code == 2
    assert sent == []


def test_fetch_previous_run_failed_skips_current_and_fails_open() -> None:
    class _FakeResponse(io.BytesIO):
        def __enter__(self) -> "_FakeResponse":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def _payload(runs: list[dict]) -> _FakeResponse:
        return _FakeResponse(json.dumps({"workflow_runs": runs}).encode("utf-8"))

    with patch.object(
        watchdog.urllib.request,
        "urlopen",
        return_value=_payload(
            [
                {"id": 200, "status": "completed", "conclusion": "success"},
                {"id": 199, "status": "completed", "conclusion": "failure"},
            ]
        ),
    ):
        assert (
            watchdog.fetch_previous_run_failed(
                "ATomchuk/Publisher-SvitloSk-2", "watchdog.yml", "tok", "200"
            )
            is True
        )

    with patch.object(
        watchdog.urllib.request,
        "urlopen",
        return_value=_payload(
            [
                {"id": 200, "status": "completed", "conclusion": "failure"},
                {"id": 199, "status": "completed", "conclusion": "success"},
            ]
        ),
    ):
        assert (
            watchdog.fetch_previous_run_failed(
                "ATomchuk/Publisher-SvitloSk-2", "watchdog.yml", "tok", "200"
            )
            is False
        )

    with patch.object(
        watchdog.urllib.request,
        "urlopen",
        side_effect=OSError("api down"),
    ):
        assert (
            watchdog.fetch_previous_run_failed(
                "ATomchuk/Publisher-SvitloSk-2", "watchdog.yml", "tok", "200"
            )
            is False
        )


def _http_error(
    code: int, url: str = "https://example.invalid/meta.json"
) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, f"HTTP {code}", hdrs=None, fp=None)  # type: ignore[arg-type]


def test_fetch_meta_retries_on_503_then_succeeds() -> None:
    class _FakeResponse(io.BytesIO):
        def __enter__(self) -> "_FakeResponse":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    expected = _meta(NOW)
    calls = 0
    delays: list[float] = []

    def _urlopen(request: object, timeout: int = 30) -> _FakeResponse:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise _http_error(503)
        return _FakeResponse(json.dumps(expected).encode("utf-8"))

    with patch.object(watchdog.urllib.request, "urlopen", side_effect=_urlopen):
        result = watchdog.fetch_meta("https://example.invalid/meta.json", sleep=delays.append)

    assert result == expected
    assert calls == 3
    assert len(delays) == 2
    for delay, base in zip(delays, watchdog.DEFAULT_FETCH_BACKOFF_SECONDS, strict=False):
        assert base * 0.8 <= delay <= base * 1.2


def test_fetch_meta_exhausts_retries_on_persistent_503() -> None:
    calls = 0
    delays: list[float] = []

    def _urlopen(request: object, timeout: int = 30) -> object:
        nonlocal calls
        calls += 1
        raise _http_error(503)

    with (
        patch.object(watchdog.urllib.request, "urlopen", side_effect=_urlopen),
        pytest.raises(urllib.error.HTTPError) as exc_info,
    ):
        watchdog.fetch_meta("https://example.invalid/meta.json", sleep=delays.append)

    assert exc_info.value.code == 503
    assert calls == watchdog.DEFAULT_FETCH_RETRIES + 1
    assert len(delays) == watchdog.DEFAULT_FETCH_RETRIES
    for delay, base in zip(delays, watchdog.DEFAULT_FETCH_BACKOFF_SECONDS, strict=True):
        assert base * 0.8 <= delay <= base * 1.2


def test_fetch_meta_does_not_retry_on_404_or_non_object_json() -> None:
    class _FakeResponse(io.BytesIO):
        def __enter__(self) -> "_FakeResponse":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    calls = 0
    delays: list[float] = []

    def _urlopen_404(request: object, timeout: int = 30) -> object:
        nonlocal calls
        calls += 1
        raise _http_error(404)

    with (
        patch.object(watchdog.urllib.request, "urlopen", side_effect=_urlopen_404),
        pytest.raises(urllib.error.HTTPError) as exc_info,
    ):
        watchdog.fetch_meta("https://example.invalid/meta.json", sleep=delays.append)

    assert exc_info.value.code == 404
    assert calls == 1
    assert delays == []

    calls = 0

    def _urlopen_list(request: object, timeout: int = 30) -> _FakeResponse:
        nonlocal calls
        calls += 1
        return _FakeResponse(b"[]")

    with (
        patch.object(watchdog.urllib.request, "urlopen", side_effect=_urlopen_list),
        pytest.raises(ValueError, match="not a JSON object"),
    ):
        watchdog.fetch_meta("https://example.invalid/meta.json", sleep=delays.append)

    assert calls == 1
    assert delays == []
