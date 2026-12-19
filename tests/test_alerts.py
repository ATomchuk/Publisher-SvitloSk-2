"""Admin alert tests (TZ section 9.2): classification, secrecy, best-effort send.

Traceability: INV-SRC-003, REQ-OPS-002, REQ-OPS-008
"""

from pathlib import Path

import pytest

from publisher.alerts import build_alert, notify_alert
from publisher.cli import main
from publisher.errors import PublisherError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _report(**overrides: object) -> dict:
    report: dict = {
        "run_id": "20261214T100000Z-abcdef01",
        "result": "ok",
        "datasets": {},
        "frozen_materials": [],
        "unknown_outcomes": [],
    }
    report.update(overrides)
    return report


class _FakeSender:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[str] = []

    def send_message(self, text: str) -> str:
        if self.fail:
            raise PublisherError("transport down")
        self.sent.append(text)
        return "1"


def test_clean_run_produces_no_alert() -> None:
    assert build_alert(_report()) is None


def test_repeated_identical_frozen_set_does_not_realert() -> None:
    """Backlog item 12: one alert per new frozen condition, not one per run.

    2026-12-17: four full runs in a row reported the same frozen forecast chart
    and produced four identical admin messages.
    """
    frozen = ["telegram:forecast:gpv:2026-12-18"]
    report = _report(frozen_materials=frozen)
    previous = _report(run_id="previous-run", frozen_materials=frozen)
    assert build_alert(report, previous=previous) is None


def test_changed_frozen_set_is_realerted() -> None:
    report = _report(frozen_materials=["telegram:gpv:2026-12-17"])
    previous = _report(run_id="previous-run", frozen_materials=["telegram:forecast:gpv:2026-12-18"])
    text = build_alert(report, previous=previous)
    assert text is not None
    assert "telegram:gpv:2026-12-17" in text


def test_first_run_with_frozen_set_alerts() -> None:
    text = build_alert(_report(frozen_materials=["telegram:gpv:2026-12-17"]))
    assert text is not None


def test_unknown_outcome_alerts_even_when_frozen_repeats() -> None:
    frozen = ["telegram:forecast:gpv:2026-12-18"]
    report = _report(frozen_materials=frozen, unknown_outcomes=["telegram:gpv:2026-12-17"])
    previous = _report(run_id="previous-run", frozen_materials=frozen)
    text = build_alert(report, previous=previous)
    assert text is not None
    assert "telegram:gpv:2026-12-17" in text


def test_failed_run_alerts_even_when_frozen_repeats() -> None:
    frozen = ["telegram:forecast:gpv:2026-12-18"]
    report = _report(result="failed", frozen_materials=frozen)
    previous = _report(run_id="previous-run", frozen_materials=frozen)
    assert build_alert(report, fatal_error="state: corrupt", previous=previous) is not None


def test_unconfirmed_dataset_status_is_reported() -> None:
    """TZ 2.6: stale/canceled address slices deserve an explicit alert."""
    report = _report(
        datasets={
            "emergency/today": {"status": "ok", "error": None},
            "planned/today": {"status": "canceled", "error": None},
            "gpv/tomorrow": {"status": "waiting", "error": None},
        }
    )
    text = build_alert(report)
    assert text is not None
    assert "не підтверджені" in text
    assert "planned/today" in text
    assert "emergency/today" not in text
    assert "gpv/tomorrow" not in text


def test_gpv_expired_is_not_reported_as_unconfirmed() -> None:
    report = _report(datasets={"gpv/today": {"status": "expired", "error": None}})
    assert build_alert(report) is None


def test_unknown_outcome_is_critical() -> None:
    text = build_alert(_report(result="partial", unknown_outcomes=["telegram:city:2026-12-14"]))
    assert text is not None
    assert "КРИТИЧНО" in text
    assert "невідомий результат" in text
    assert "20261214T100000Z-abcdef01" in text


def test_failed_state_run_is_critical_without_raw_error() -> None:
    text = build_alert(_report(result="failed"), fatal_error="state: corrupt at /secret/path")
    assert text is not None
    assert "пам'ять станів" in text
    assert "/secret/path" not in text
    assert "corrupt" not in text


def test_failed_manifest_run_is_critical() -> None:
    text = build_alert(_report(result="failed"), fatal_error="manifest unavailable")
    assert text is not None
    assert "маніфест" in text


def test_frozen_and_unparsed_are_significant() -> None:
    text = build_alert(
        _report(
            result="partial",
            frozen_materials=["telegram:gpv:2026-12-15"],
            datasets={
                "gpv/tomorrow": {"status": "updated", "unparsed_notice": "broken", "error": None}
            },
        )
    )
    assert text is not None
    assert "УВАГА" in text
    assert "КРИТИЧНО" not in text
    assert "telegram:gpv:2026-12-15" in text
    assert "unparsed_notice" in text
    assert "broken" not in text


def test_long_frozen_list_is_truncated() -> None:
    frozen = [f"telegram:okrug:2026-12-14:k{i}" for i in range(8)]
    text = build_alert(_report(result="partial", frozen_materials=frozen))
    assert text is not None
    assert "та інші (3)" in text


@pytest.mark.parametrize(
    ("report", "fatal", "expected"),
    [
        (_report(), None, "no-alert"),
        (_report(result="partial", frozen_materials=["telegram:cover:2026-12-14"]), None, "sent"),
        (_report(result="failed"), "state: down", "sent"),
    ],
)
def test_notify_alert_statuses(report: dict, fatal: str | None, expected: str) -> None:
    sender = _FakeSender()
    assert notify_alert(report, sender, fatal) == expected
    assert len(sender.sent) == (0 if expected == "no-alert" else 1)


def test_notify_alert_failure_is_best_effort() -> None:
    sender = _FakeSender(fail=True)
    report = _report(result="partial", frozen_materials=["telegram:cover:2026-12-14"])
    assert notify_alert(report, sender) == "failed"


def test_cli_constructs_alert_client_for_feed_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """feed-only runs still get an alert client; a clean run sends nothing."""
    constructed: list[str] = []
    sent: list[str] = []

    class _FakeClient:
        def __init__(self, token: str, chat_id: str) -> None:
            constructed.append(chat_id)

        def send_message(self, text: str) -> str:
            sent.append(text)
            return "1"

    monkeypatch.setattr("publisher.cli.RealTelegramClient", _FakeClient)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "admin-chat")
    code = main(
        [
            "feed-only",
            "--fixtures",
            str(FIXTURES),
            "--date",
            "2026-12-11",
            "--state-dir",
            str(tmp_path / "state-data"),
        ]
    )
    assert code == 0
    assert constructed == ["admin-chat"]
    assert sent == []
