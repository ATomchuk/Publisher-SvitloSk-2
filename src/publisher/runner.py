"""Core run orchestration (TZ section 6.3 steps 1-4 plus report/state).

Publishing steps (desired materials, channel edits) land in later phase-1
steps; this module owns clock fixing, source verification, model building,
state bookkeeping for verified datasets, and the run report.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from publisher.errors import PublisherError, SchemaInvalid, SourceUnavailable
from publisher.model import (
    AddressSlice,
    GpvSlice,
    Profile,
    parse_address_slice,
    parse_gpv_slice,
    parse_profile,
)
from publisher.report import build_report
from publisher.source import USED_KEYS, SourceClient, SourceSnapshot
from publisher.state import StateStore, touch_successful_runs
from publisher.timectx import KYIV, RunContext, iso


@dataclass
class CoreRun:
    """Result of the core (pre-publishing) part of a run."""

    result: str
    report: dict[str, Any]
    snapshot: SourceSnapshot
    address_slices: dict[str, AddressSlice] = field(default_factory=dict)
    gpv_slices: dict[str, GpvSlice] = field(default_factory=dict)
    profile: Profile | None = None
    fatal_error: str | None = None


def run_core(
    *,
    source: SourceClient,
    ctx: RunContext,
    mode: str,
    state_store: StateStore | None = None,
    write_state: bool = False,
    config: dict[str, Any] | None = None,
    finished_at: datetime | None = None,
) -> CoreRun:
    """Verify sources, build models and the report; optionally persist state.

    ``write_state`` (mode ``full``) records successful source verifications
    in state. ``dry-run`` never touches the store.
    """
    finished = finished_at or datetime.now(KYIV)
    run_config = config or {}
    try:
        snapshot = source.collect(ctx)
    except (SourceUnavailable, SchemaInvalid) as exc:
        snapshot = SourceSnapshot()
        report = build_report(
            run_id=ctx.run_id(),
            started_at=ctx.now,
            finished_at=finished,
            mode=mode,
            result="failed",
            snapshot=snapshot,
            profile_error=str(exc),
            config=run_config,
        )
        return CoreRun(result="failed", report=report, snapshot=snapshot, fatal_error=str(exc))

    address_slices: dict[str, AddressSlice] = {}
    gpv_slices: dict[str, GpvSlice] = {}
    for key, item in snapshot.datasets.items():
        if item.integrity_ok and item.payload is not None:
            if key.startswith("gpv/"):
                gpv_slices[key] = parse_gpv_slice(key, item.payload)
            elif item.usable:
                address_slices[key] = parse_address_slice(key, item.payload)

    profile: Profile | None = None
    profile_error = snapshot.profile_error
    if snapshot.profile is not None:
        try:
            profile = parse_profile(snapshot.profile)
        except (KeyError, TypeError, ValueError) as exc:
            profile_error = f"parse: {exc}"

    has_integrity_error = any(item.error is not None for item in snapshot.datasets.values())
    result = "partial" if has_integrity_error or profile_error else "ok"
    fatal_error: str | None = None

    if write_state and state_store is not None:
        try:
            state = state_store.read()
            usable_keys = [k for k in USED_KEYS if snapshot.datasets[k].usable]
            touch_successful_runs(state, iso(ctx.now), usable_keys)
            state_store.write(state)
        except PublisherError as exc:
            result = "failed"
            fatal_error = f"state: {exc}"

    report = build_report(
        run_id=ctx.run_id(),
        started_at=ctx.now,
        finished_at=finished,
        mode=mode,
        result=result,
        snapshot=snapshot,
        profile_error=profile_error,
        config=run_config,
    )
    return CoreRun(
        result=result,
        report=report,
        snapshot=snapshot,
        address_slices=address_slices,
        gpv_slices=gpv_slices,
        profile=profile,
        fatal_error=fatal_error,
    )
