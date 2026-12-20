"""History retention and day-journal files (ADR-0006).

The channel posts are the long-term history; the state file keeps only an
operational window: the cumulative day log and material records needed for
reconciliation are pruned after ``HISTORY_RETENTION_DAYS``. Closed days are also
snapshotted as ``journal/<date>.json`` and every live run appends one line to
``reports/<date>.jsonl`` so the operational history survives outside the single
``state.json`` commit.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from publisher.daylog import prune_day_log
from publisher.timectx import RunContext, parse_dt

HISTORY_RETENTION_DAYS = 35
JOURNAL_KIND = "svitlosk.journal"
MATERIAL_CHANNELS = ("telegram", "facebook")
#: States that must survive pruning until an operator resolves them.
KEEP_STATES = frozenset({"unknown_outcome", "cleanup_pending"})


def retention_cutoff(ctx: RunContext, days: int = HISTORY_RETENTION_DAYS) -> str:
    """Oldest date kept in the operational window (inclusive)."""
    return (ctx.today - timedelta(days=days)).isoformat()


def archive_legacy_records(state: dict[str, Any], *, ctx: RunContext) -> int:
    """Mark records older than yesterday as archived history (pre-ADR-0003 data).

    Records created before the day-log rollout were never finalized; they must
    not stay ``active`` forever, otherwise the state keeps claiming they can be
    edited. Their posts are history and are not touched.
    """
    yesterday_iso = (ctx.today - timedelta(days=1)).isoformat()
    archived = 0
    for record in state.get("materials", []):
        if not isinstance(record, dict):
            continue
        if record.get("channel") not in MATERIAL_CHANNELS:
            continue
        target = record.get("target_date")
        if not isinstance(target, str) or target >= yesterday_iso:
            continue
        if record.get("op_state") in {"active", "frozen"}:
            record.update({"op_state": "archived", "op_reason": "day closed (legacy)"})
            archived += 1
    return archived


def apply_retention(
    state: dict[str, Any],
    *,
    ctx: RunContext,
    days: int = HISTORY_RETENTION_DAYS,
    history_dir: Path | None = None,
) -> dict[str, int]:
    """Prune state records and history files outside the retention window."""
    cutoff = retention_cutoff(ctx, days)
    removed_log = prune_day_log(state, before_date_iso=cutoff)
    materials = state.get("materials")
    removed_materials = 0
    if isinstance(materials, list):
        keep: list[Any] = []
        for record in materials:
            if not isinstance(record, dict):
                keep.append(record)
                continue
            target = record.get("target_date")
            if record.get("channel") not in MATERIAL_CHANNELS or not isinstance(target, str):
                keep.append(record)
                continue
            if target >= cutoff or record.get("op_state") in KEEP_STATES:
                keep.append(record)
                continue
            removed_materials += 1
        state["materials"] = keep
    journal_removed = 0
    reports_removed = 0
    if history_dir is not None:
        journal_removed = _prune_history_files(
            history_dir / "journal", suffix=".json", cutoff=cutoff
        )
        reports_removed = _prune_history_files(
            history_dir / "reports", suffix=".jsonl", cutoff=cutoff
        )
    return {
        "day_log": removed_log,
        "materials": removed_materials,
        "journal": journal_removed,
        "reports": reports_removed,
    }


def _prune_history_files(directory: Path, *, suffix: str, cutoff: str) -> int:
    """Delete dated history files older than ``cutoff``; ignore foreign files."""
    if not directory.is_dir():
        return 0
    removed = 0
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix != suffix:
            continue
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day.isoformat() < cutoff:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def journal_entries(state: dict[str, Any], date_iso: str) -> list[dict[str, Any]]:
    """Day-log entries of one closed day, sorted for a stable snapshot."""
    log = state.get("day_log")
    if not isinstance(log, list):
        return []
    entries = [entry for entry in log if isinstance(entry, dict) and entry.get("date") == date_iso]
    return sorted(
        entries, key=lambda entry: (str(entry.get("category")), str(entry.get("event_uid")))
    )


def log_covers_day(state: dict[str, Any], date_iso: str) -> bool:
    """True when the cumulative log started before the given day's midnight."""
    started_raw = state.get("day_log_started_at")
    started = parse_dt(started_raw) if isinstance(started_raw, str) else None
    if started is None:
        return False
    try:
        day = date.fromisoformat(date_iso)
    except ValueError:
        return False
    midnight = datetime.combine(day, time.min, tzinfo=started.tzinfo)
    return started < midnight


def write_journal(state: dict[str, Any], *, date_iso: str, history_dir: Path) -> Path | None:
    """Write ``journal/<date>.json`` for a closed day.

    An empty day covered by the log is snapshotted too (``entries: []``), so
    every closed day has a journal. Days before the log started (migration)
    have nothing trustworthy to snapshot and return None.
    """
    entries = journal_entries(state, date_iso)
    if not entries and not log_covers_day(state, date_iso):
        return None
    payload = {
        "schema_version": 1,
        "kind": JOURNAL_KIND,
        "date": date_iso,
        "entries": entries,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path = history_dir / "journal" / f"{date_iso}.json"
    _atomic_write(path, text.encode("utf-8"))
    return path


def append_report(
    report: dict[str, Any],
    *,
    history_dir: Path,
    run_date: date,
) -> Path:
    """Append one run report line to ``reports/<date>.jsonl``."""
    path = history_dir / "reports" / f"{run_date.isoformat()}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(report, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
    return path
