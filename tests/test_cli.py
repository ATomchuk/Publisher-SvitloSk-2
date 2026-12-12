"""CLI scaffold smoke tests: fixed TZ section 9.1 mode enumeration."""

import pytest

from publisher.cli import MODES, main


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


def test_mode_stub_reports_not_implemented(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["dry-run"]) == 2
    assert "not implemented" in capsys.readouterr().err


def test_state_dump_stub_reports_not_implemented(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["state", "dump"]) == 2
    assert "state dump" in capsys.readouterr().err
