"""Single-run lock on the state branch (backlog item 8).

GitHub Actions already serialises publisher runs through the ``concurrency``
group, but a manual run from another machine (or a second environment) can
overlap with it. The lock file lives next to ``state.json`` on the ``state``
branch, so an overlap is visible in history; a lock older than the TTL is taken
over automatically, because a crashed run must not block the next one forever.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

LOCK_FILE = "run.lock.json"
DEFAULT_TTL_MINUTES = 30


@dataclass(frozen=True)
class LockHolder:
    """Who holds the current lock."""

    run_id: str
    started_at: str


def lock_path(state_dir: Path) -> Path:
    """Path of the lock file inside the state directory."""
    return state_dir / LOCK_FILE


def read_lock(state_dir: Path) -> LockHolder | None:
    """Current lock, or None when there is none / it is unreadable."""
    path = lock_path(state_dir)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    run_id = payload.get("run_id")
    started_at = payload.get("started_at")
    if not isinstance(run_id, str) or not isinstance(started_at, str):
        return None
    return LockHolder(run_id=run_id, started_at=started_at)


def acquire_lock(
    state_dir: Path,
    *,
    run_id: str,
    now: datetime,
    ttl_minutes: int = DEFAULT_TTL_MINUTES,
) -> LockHolder | None:
    """Take the lock; return the holder that blocks this run (None when acquired)."""
    existing = read_lock(state_dir)
    if existing is not None and existing.run_id != run_id:
        try:
            started = datetime.fromisoformat(existing.started_at)
        except ValueError:
            started = None
        if (
            started is not None
            and started.tzinfo is not None
            and now - started < timedelta(minutes=ttl_minutes)
        ):
            return existing
    payload = {"run_id": run_id, "started_at": now.isoformat()}
    write_lock(state_dir, payload)
    return None


def write_lock(state_dir: Path, payload: dict[str, str]) -> None:
    """Atomically replace the lock file."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = lock_path(state_dir)
    handle, tmp_name = tempfile.mkstemp(dir=state_dir, prefix=".run.lock-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True)
            stream.write("\n")
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def release_lock(state_dir: Path, *, run_id: str) -> bool:
    """Remove the lock when it belongs to ``run_id``; never touch a foreign lock."""
    existing = read_lock(state_dir)
    if existing is not None and existing.run_id != run_id:
        return False
    path = lock_path(state_dir)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True
