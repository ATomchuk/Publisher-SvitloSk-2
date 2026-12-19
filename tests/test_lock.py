"""Run-lock tests (backlog item 8).

Traceability: REQ-OPS-009
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from publisher.lock import acquire_lock, lock_path, read_lock, release_lock

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def test_second_run_is_blocked_while_lock_is_fresh(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    assert acquire_lock(state_dir, run_id="run-a", now=NOW) is None
    holder = read_lock(state_dir)
    assert holder is not None and holder.run_id == "run-a"
    blocking = acquire_lock(state_dir, run_id="run-b", now=NOW + timedelta(minutes=5))
    assert blocking is not None and blocking.run_id == "run-a"
    assert read_lock(state_dir) is not None
    assert read_lock(state_dir).run_id == "run-a"  # foreign lock is not overwritten


def test_release_only_removes_own_lock(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    acquire_lock(state_dir, run_id="run-a", now=NOW)
    assert release_lock(state_dir, run_id="run-b") is False
    assert lock_path(state_dir).exists()
    assert release_lock(state_dir, run_id="run-a") is True
    assert not lock_path(state_dir).exists()


def test_stale_lock_is_taken_over(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    acquire_lock(state_dir, run_id="run-a", now=NOW, ttl_minutes=30)
    blocking = acquire_lock(state_dir, run_id="run-b", now=NOW + timedelta(minutes=31))
    assert blocking is None
    holder = read_lock(state_dir)
    assert holder is not None and holder.run_id == "run-b"


def test_corrupt_lock_is_taken_over(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    lock_path(state_dir).write_text("{not json", encoding="utf-8")
    assert acquire_lock(state_dir, run_id="run-b", now=NOW) is None
    holder = read_lock(state_dir)
    assert holder is not None and holder.run_id == "run-b"


def test_same_run_keeps_its_lock(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    acquire_lock(state_dir, run_id="run-a", now=NOW)
    assert acquire_lock(state_dir, run_id="run-a", now=NOW + timedelta(minutes=1)) is None
    holder = read_lock(state_dir)
    assert holder is not None and holder.run_id == "run-a"
