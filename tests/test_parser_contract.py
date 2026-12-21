"""Parser contract lock tests (ADR-0008).

Traceability: REQ-DOC-005
"""

import importlib.util
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import pytest
import yaml

_TOOL = Path(__file__).resolve().parents[1] / "tools" / "sync_parser_contract.py"
_spec = importlib.util.spec_from_file_location("sync_parser_contract", _TOOL)
assert _spec is not None and _spec.loader is not None
contract: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

NOW = datetime(2026, 12, 16, 14, 0, tzinfo=UTC)
COMMIT = "a" * 40


def _files(**overrides: bytes) -> dict[str, bytes]:
    return {
        remote_path: overrides.get(remote_path, f"// {remote_path}".encode())
        for remote_path in contract.VENDORED
    }


def _lock(files: dict[str, bytes], *, manifest: dict | None = None) -> dict:
    return contract.build_lock(
        commit=COMMIT,
        fetched_at=NOW,
        remote_files=files,
        manifest=manifest or {"schema_version": "1.0"},
    )


def test_build_lock_records_hashes_commit_and_manifest() -> None:
    files = _files()
    lock = _lock(files)
    assert lock["version"] == 1
    assert lock["source"]["commit"] == COMMIT
    assert lock["source"]["repo"] == "ATomchuk/Parser-SvitloSk-2"
    assert lock["manifest"]["schema_version"] == "1.0"
    entries = contract.lock_files(lock)
    assert set(entries) == set(contract.VENDORED)
    first = entries["schemas/manifest.schema.json"]
    assert first["sha256"] == contract.sha256(files["schemas/manifest.schema.json"])
    assert first["local"] == "manifest.schema.json"


def test_compare_local_detects_missing_and_tampered(tmp_path: Path) -> None:
    files = _files()
    lock = _lock(files)
    for remote_path, local_name in contract.VENDORED.items():
        (tmp_path / local_name).write_bytes(files[remote_path])
    assert contract.compare_local(lock, tmp_path) == []

    (tmp_path / "status.schema.json").write_bytes(b"tampered")
    (tmp_path / "gpv-slice.schema.json").unlink()
    problems = contract.compare_local(lock, tmp_path)
    assert len(problems) == 2
    assert any("status.schema.json" in problem for problem in problems)
    assert any(
        "gpv-slice.schema.json" in problem and "відсутній" in problem for problem in problems
    )


def test_compare_remote_reports_changed_schema() -> None:
    files = _files()
    lock = _lock(files)
    assert contract.compare_remote(lock, files) == []
    changed = dict(files)
    changed["schemas/gpv-slice.schema.json"] = b"new schema"
    problems = contract.compare_remote(lock, changed)
    assert len(problems) == 1
    assert "gpv-slice.schema.json" in problems[0]


def test_manifest_problems_checks_version_and_major() -> None:
    lock = _lock(_files())
    assert contract.manifest_problems(lock, {"schema_version": "1.0"}) == []
    major_one = {"schema_version": "1.0", "data_contract": {"major": 1}}
    assert contract.manifest_problems(lock, major_one) == []
    assert contract.manifest_problems(lock, {"schema_version": "2.0"})
    major_two = {"schema_version": "1.0", "data_contract": {"major": 2}}
    assert contract.manifest_problems(lock, major_two)


def test_missing_lock_entry_is_reported() -> None:
    files = _files()
    lock = _lock(files)
    lock["files"] = [entry for entry in lock["files"] if "status" not in entry["path"]]
    problems = contract.compare_local(lock, Path("/nonexistent"))
    assert any("немає запису" in problem for problem in problems)


class _FakeResponse(io.BytesIO):
    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _write_local_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, bytes],
) -> None:
    contract_dir = tmp_path / "parser"
    contract_dir.mkdir()
    for remote_path, local_name in contract.VENDORED.items():
        (contract_dir / local_name).write_bytes(files[remote_path])
    lock_path = contract_dir / "CONTRACT.lock.yml"
    lock_path.write_text(
        yaml.safe_dump(_lock(files), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(contract, "CONTRACT_DIR", contract_dir)
    monkeypatch.setattr(contract, "LOCK_PATH", lock_path)


def test_ensure_drift_issue_creates_when_none_open() -> None:
    calls: list[tuple[str, str, bytes | None]] = []

    def _urlopen(req: object, timeout: int = 20) -> _FakeResponse:
        url = req.full_url  # type: ignore[attr-defined]
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        data = getattr(req, "data", None)
        calls.append((method, url, data))
        if method == "GET":
            return _FakeResponse(b"[]")
        return _FakeResponse(b'{"number": 1}')

    with patch.object(contract.urllib.request, "urlopen", side_effect=_urlopen):
        result = contract.ensure_drift_issue(
            "ATomchuk/Publisher-SvitloSk-2",
            "gh-tok",
            ["drift: changed schema"],
            parser_commit="b" * 40,
            locked_commit=COMMIT,
        )
    assert result == "created"
    assert [c[0] for c in calls] == ["GET", "POST"]
    assert calls[1][2] is not None
    payload = json.loads(calls[1][2].decode("utf-8"))
    assert payload["title"] == contract.DRIFT_ISSUE_TITLE
    assert contract.DRIFT_ISSUE_MARKER in payload["body"]


def test_ensure_drift_issue_skips_when_already_open() -> None:
    existing = [{"title": "other", "body": f"info {contract.DRIFT_ISSUE_MARKER}"}]
    calls: list[str] = []

    def _urlopen(req: object, timeout: int = 20) -> _FakeResponse:
        calls.append(req.get_method() if hasattr(req, "get_method") else "GET")
        return _FakeResponse(json.dumps(existing).encode("utf-8"))

    with patch.object(contract.urllib.request, "urlopen", side_effect=_urlopen):
        result = contract.ensure_drift_issue(
            "ATomchuk/Publisher-SvitloSk-2",
            "gh-tok",
            ["drift: changed schema"],
        )
    assert result == "existing"
    assert calls == ["GET"]


def test_ensure_drift_issue_ignores_pull_requests() -> None:
    open_pr = [
        {
            "title": contract.DRIFT_ISSUE_TITLE,
            "body": contract.DRIFT_ISSUE_MARKER,
            "pull_request": {"url": "https://example.invalid/pr/1"},
        }
    ]
    calls: list[str] = []

    def _urlopen(req: object, timeout: int = 20) -> _FakeResponse:
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        calls.append(method)
        if method == "GET":
            return _FakeResponse(json.dumps(open_pr).encode("utf-8"))
        return _FakeResponse(b'{"number": 2}')

    with patch.object(contract.urllib.request, "urlopen", side_effect=_urlopen):
        result = contract.ensure_drift_issue(
            "ATomchuk/Publisher-SvitloSk-2",
            "gh-tok",
            ["drift: changed schema"],
        )
    assert result == "created"
    assert calls == ["GET", "POST"]


def test_main_check_drift_opens_issue_and_notifies_telegram(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = _files()
    _write_local_snapshot(tmp_path, monkeypatch, files)
    changed = dict(files)
    changed["schemas/status.schema.json"] = b"changed"
    monkeypatch.setenv("GITHUB_REPOSITORY", "ATomchuk/Publisher-SvitloSk-2")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-tok")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")

    issues: list[list[str]] = []
    alerts: list[list[str]] = []

    def _open_issue(*args: object, **kwargs: object) -> str:
        issues.append(list(args[2]))  # type: ignore[arg-type]
        return "created"

    def _send_tg(bot_token: str, chat_id: str, problems: list[str]) -> bool:
        alerts.append(problems)
        return True

    code = contract.main(
        ["--check", "--open-issue", "--notify-telegram"],
        fetch_schemas=lambda: changed,
        fetch_manifest=lambda: {"schema_version": "1.0"},
        fetch_commit=lambda: "b" * 40,
        open_issue_fn=_open_issue,
        send_telegram_fn=_send_tg,
    )
    assert code == 1
    assert len(issues) == 1
    assert len(alerts) == 1


def test_main_check_drift_suppresses_telegram_when_issue_already_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = _files()
    _write_local_snapshot(tmp_path, monkeypatch, files)
    changed = dict(files)
    changed["schemas/status.schema.json"] = b"changed"
    monkeypatch.setenv("GITHUB_REPOSITORY", "ATomchuk/Publisher-SvitloSk-2")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-tok")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")

    alerts: list[list[str]] = []
    code = contract.main(
        ["--check", "--open-issue", "--notify-telegram"],
        fetch_schemas=lambda: changed,
        fetch_manifest=lambda: {"schema_version": "1.0"},
        fetch_commit=lambda: "b" * 40,
        open_issue_fn=lambda *args, **kwargs: "existing",
        send_telegram_fn=lambda *args: alerts.append(list(args[2])) or True,
    )
    assert code == 1
    assert alerts == []


def test_main_check_no_drift_does_not_open_issue_or_alert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = _files()
    _write_local_snapshot(tmp_path, monkeypatch, files)
    monkeypatch.setenv("GITHUB_REPOSITORY", "ATomchuk/Publisher-SvitloSk-2")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-tok")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "42")

    issues: list[str] = []
    alerts: list[str] = []
    code = contract.main(
        ["--check", "--open-issue", "--notify-telegram"],
        fetch_schemas=lambda: files,
        fetch_manifest=lambda: {"schema_version": "1.0"},
        fetch_commit=lambda: COMMIT,
        open_issue_fn=lambda *args, **kwargs: issues.append("x") or "created",
        send_telegram_fn=lambda *args: alerts.append("x") or True,
    )
    assert code == 0
    assert issues == []
    assert alerts == []
