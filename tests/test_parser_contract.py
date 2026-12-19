"""Parser contract lock tests (ADR-0008).

Traceability: REQ-DOC-005
"""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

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
