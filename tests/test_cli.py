"""CLI tests: fixed TZ mode enumeration plus core dry-run/state behaviour.

Traceability: REQ-OPS-001, REQ-OPS-005, REQ-SRC-004
"""

import json
from pathlib import Path

import pytest

from publisher.cli import MODES, main

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_modes_match_tz_enumeration() -> None:
    assert MODES == (
        "full",
        "dry-run",
        "event",
        "fallback",
        "rollover",
        "telegram-only",
        "facebook-only",
        "feed-only",
        "graphic-only",
    )


def test_help_lists_modes(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    for mode in MODES:
        assert mode in out


def test_dry_run_on_fixtures_writes_no_state(tmp_path: Path) -> None:
    state_dir = tmp_path / "state-data"
    report_out = tmp_path / "run-report.json"
    code = main(
        [
            "dry-run",
            "--fixtures",
            str(FIXTURES),
            "--date",
            "2026-12-11",
            "--state-dir",
            str(state_dir),
            "--report-out",
            str(report_out),
        ]
    )
    assert code == 0
    assert not (state_dir / "state.json").exists()
    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["mode"] == "dry-run"
    assert report["result"] == "ok"
    assert report["datasets"]["emergency/today"]["status"] == "ok"
    assert "planned/upcoming" in report["unknown_datasets"]


def test_full_updates_state_on_fixtures(tmp_path: Path) -> None:
    state_dir = tmp_path / "state-data"
    code = main(
        [
            "full",
            "--fixtures",
            str(FIXTURES),
            "--date",
            "2026-12-11",
            "--state-dir",
            str(state_dir),
        ]
    )
    assert code == 0
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["last_successful_runs"]["source:emergency/today"]


def test_state_dump_empty_and_filled(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["state", "dump", "--state-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["schema_version"] == 2
    assert (
        main(
            [
                "full",
                "--fixtures",
                str(FIXTURES),
                "--date",
                "2026-12-11",
                "--state-dir",
                str(tmp_path),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["state", "dump", "--state-dir", str(tmp_path)]) == 0
    dumped = json.loads(capsys.readouterr().out)
    assert dumped["last_successful_runs"]


def test_future_mode_stub_reports_not_implemented(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["graphic-only"]) == 2
    assert "not implemented" in capsys.readouterr().err


def test_failed_run_returns_exit_code_one(tmp_path: Path) -> None:
    state_dir = tmp_path / "state-data"
    state_dir.mkdir()
    (state_dir / "state.json").write_text("not json", encoding="utf-8")
    code = main(
        [
            "full",
            "--fixtures",
            str(FIXTURES),
            "--date",
            "2026-12-11",
            "--state-dir",
            str(state_dir),
        ]
    )
    assert code == 1


def test_second_full_run_is_blocked_by_the_lock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state_dir = tmp_path / "state-data"
    code = main(
        [
            "full",
            "--fixtures",
            str(FIXTURES),
            "--date",
            "2026-12-11",
            "--state-dir",
            str(state_dir),
        ]
    )
    assert code == 0
    # The lock is written before the work and released afterwards.
    assert not (state_dir / "run.lock.json").exists()
    (state_dir / "run.lock.json").write_text(
        '{"run_id": "other-run", "started_at": "2999-01-01T00:00:00+00:00"}',
        encoding="utf-8",
    )
    blocked = main(
        [
            "full",
            "--fixtures",
            str(FIXTURES),
            "--date",
            "2026-12-11",
            "--state-dir",
            str(state_dir),
        ]
    )
    assert blocked == 3
    assert "holds the lock" in capsys.readouterr().err
