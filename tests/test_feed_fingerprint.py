"""Fingerprint gate tests (TZ section 8): unchanged hashes must not skip
the forecast set after 12:00 Europe/Kyiv while tomorrow's cover is not
published yet (regression from the live miss on 2026-12-15).

Traceability: REQ-OPS-004
"""

import importlib.util
import json
from datetime import datetime
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo

import pytest

_TOOL = Path(__file__).resolve().parents[1] / "tools" / "feed_fingerprint.py"
_spec = importlib.util.spec_from_file_location("feed_fingerprint", _TOOL)
assert _spec is not None and _spec.loader is not None
fingerprint: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fingerprint)

KYIV = ZoneInfo("Europe/Kyiv")
SHAS = {key: f"{index:064x}" for index, key in enumerate(fingerprint.USED_KEYS, start=1)}


def _report(
    path: Path,
    *,
    finished_at: str | None = None,
    result: str | None = None,
    mode: str | None = None,
) -> str:
    payload = {"datasets": {key: {"sha256": sha} for key, sha in SHAS.items()}}
    if finished_at is not None:
        payload["finished_at"] = finished_at
    if result is not None:
        payload["result"] = result
    if mode is not None:
        payload["mode"] = mode
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def _state(path: Path, materials: list[tuple[str, str | None]]) -> str:
    payload = {
        "materials": [{"material_key": key, "remote_id": remote_id} for key, remote_id in materials]
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def _gate(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *,
    now: datetime,
    state_materials: list[tuple[str, str | None]] | None,
    tmp_path: Path,
    current: dict[str, str] | None = None,
    report_finished_at: str | None = None,
    report_result: str | None = None,
    report_mode: str | None = None,
) -> dict[str, str]:
    monkeypatch.delenv("PUBLISHER_FORCE", raising=False)
    argv = [
        "--previous-report",
        _report(
            tmp_path / "run-report.json",
            finished_at=report_finished_at,
            result=report_result,
            mode=report_mode,
        ),
    ]
    if state_materials is not None:
        argv += ["--previous-state", _state(tmp_path / "state.json", state_materials)]
    shas = SHAS if current is None else current
    code = fingerprint.main(argv, now=now, fetch_shas=lambda _url: shas)
    assert code == 0
    return dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())


TODAY_COVER = ("telegram:cover:2026-12-15", "101")
TOMORROW_COVER = ("telegram:forecast:cover:2026-12-16", "201")
FB_TODAY = ("facebook:cover_post:2026-12-15", "301")
FB_TOMORROW = ("facebook:forecast_post:2026-12-16", "401")
TOMORROW_GPV = ("telegram:forecast:gpv:2026-12-16", "501")
FB_TOMORROW_GPV = ("facebook:forecast_gpv:2026-12-16", "601")
EVENING_COVERS = [TODAY_COVER, TOMORROW_COVER, FB_TODAY, FB_TOMORROW]


def test_after_noon_unchanged_without_tomorrow_cover_forces_forecast(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 13, 25, tzinfo=KYIV),
        state_materials=[TODAY_COVER],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "forecast_pending"}


def test_after_noon_unchanged_with_tomorrow_cover_skips(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 13, 25, tzinfo=KYIV),
        state_materials=[TODAY_COVER, TOMORROW_COVER, FB_TODAY, FB_TOMORROW],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "false", "reason": "datasets_unchanged"}


def test_tomorrow_cover_without_remote_id_is_still_pending(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 21, 5, tzinfo=KYIV),
        state_materials=[TODAY_COVER, ("telegram:forecast:cover:2026-12-16", None)],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "forecast_pending"}


def test_facebook_in_use_but_forecast_missing_is_pending(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 13, 25, tzinfo=KYIV),
        state_materials=[TODAY_COVER, TOMORROW_COVER, FB_TODAY],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "forecast_pending"}


def test_no_facebook_in_state_does_not_require_facebook_forecast(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 13, 25, tzinfo=KYIV),
        state_materials=[TODAY_COVER, TOMORROW_COVER],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "false", "reason": "datasets_unchanged"}


def test_before_noon_missing_today_cover_is_today_pending(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 8, 25, tzinfo=KYIV),
        state_materials=[],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "today_pending"}


def test_missing_state_file_falls_back_to_hash_logic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 13, 25, tzinfo=KYIV),
        state_materials=None,
        tmp_path=tmp_path,
    )
    assert result == {"changed": "false", "reason": "datasets_unchanged"}


def test_time_gate_window_still_forces(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 12, 10, tzinfo=KYIV),
        state_materials=[TODAY_COVER, TOMORROW_COVER],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "time_gate"}


def test_evening_gate_forces_gpv_check_at_2000(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After 20:00 the heavy phase must run even if no dataset changed."""
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 20, 10, tzinfo=KYIV),
        state_materials=[TODAY_COVER, TOMORROW_COVER, FB_TODAY, FB_TOMORROW],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "time_gate"}


def test_missing_gpv_forces_heavy_phase_after_the_evening_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After 20:30 a still-missing tomorrow GPV keeps forcing the check."""
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 20, 31, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "gpv_pending"}


def test_gpv_pending_forces_until_midnight(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 23, 59, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "gpv_pending"}


def test_published_gpv_lets_the_evening_heavy_phase_skip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 20, 31, tzinfo=KYIV),
        state_materials=[*EVENING_COVERS, TOMORROW_GPV, FB_TOMORROW_GPV],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "false", "reason": "datasets_unchanged"}


def test_missing_gpv_before_2000_is_normal_waiting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 19, 59, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
    )
    assert result == {"changed": "false", "reason": "datasets_unchanged"}


def test_missing_facebook_gpv_after_2000_is_pending_when_facebook_is_used(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 21, 30, tzinfo=KYIV),
        state_materials=[*EVENING_COVERS, TOMORROW_GPV],
        tmp_path=tmp_path,
    )
    assert result == {"changed": "true", "reason": "gpv_pending"}


def test_datasets_changed_takes_precedence_over_pending(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = dict(SHAS)
    changed["planned/tomorrow"] = "f" * 64
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 13, 25, tzinfo=KYIV),
        state_materials=[TODAY_COVER],
        tmp_path=tmp_path,
        current=changed,
    )
    assert result == {"changed": "true", "reason": "datasets_changed"}


def test_state_covers_unparsable_returns_none(tmp_path: Path) -> None:
    broken = tmp_path / "state.json"
    broken.write_text("not json", encoding="utf-8")
    assert fingerprint._state_covers(str(broken)) is None
    assert fingerprint._state_covers(str(tmp_path / "missing.json")) is None
    assert fingerprint._state_covers(None) is None


def test_successful_heavy_run_in_current_window_skips_repeat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 12, 10, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
        report_finished_at="2026-12-15T12:05:00+02:00",
        report_result="ok",
        report_mode="full",
    )
    assert result == {"changed": "false", "reason": "datasets_unchanged"}


@pytest.mark.parametrize("failed_result", ["failed", "partial"])
def test_failed_or_partial_run_in_window_still_forces_retry(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    failed_result: str,
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 12, 10, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
        report_finished_at="2026-12-15T12:05:00+02:00",
        report_result=failed_result,
        report_mode="full",
    )
    assert result == {"changed": "true", "reason": "time_gate"}


def test_successful_run_from_previous_window_does_not_suppress_time_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 12, 10, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
        report_finished_at="2026-12-15T11:25:00+02:00",
        report_result="ok",
        report_mode="full",
    )
    assert result == {"changed": "true", "reason": "time_gate"}


def test_missing_state_still_forces_time_gate_even_after_ok_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 12, 10, tzinfo=KYIV),
        state_materials=None,
        tmp_path=tmp_path,
        report_finished_at="2026-12-15T12:05:00+02:00",
        report_result="ok",
        report_mode="full",
    )
    assert result == {"changed": "true", "reason": "time_gate"}


def test_dry_run_report_never_suppresses_time_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 12, 10, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
        report_finished_at="2026-12-15T12:05:00+02:00",
        report_result="ok",
        report_mode="dry-run",
    )
    assert result == {"changed": "true", "reason": "time_gate"}


def test_pending_gpv_still_forces_after_successful_run_in_evening_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 20, 10, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
        report_finished_at="2026-12-15T20:05:00+02:00",
        report_result="ok",
        report_mode="full",
    )
    assert result == {"changed": "true", "reason": "gpv_pending"}


def test_changed_datasets_still_force_after_successful_run_in_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = dict(SHAS)
    changed["planned/tomorrow"] = "f" * 64
    result = _gate(
        capsys,
        monkeypatch,
        now=datetime(2026, 12, 15, 12, 10, tzinfo=KYIV),
        state_materials=EVENING_COVERS,
        tmp_path=tmp_path,
        current=changed,
        report_finished_at="2026-12-15T12:05:00+02:00",
        report_result="ok",
        report_mode="full",
    )
    assert result == {"changed": "true", "reason": "datasets_changed"}
