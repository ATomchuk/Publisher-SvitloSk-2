"""Core run orchestration (TZ section 6.3) plus Telegram text publishing.

Step 1 built verification/models/report/state; step 2 adds Telegram text
materials (create/edit in place, splitting, status post). Photo materials
(step 3) and the data feed (step 4) plug into the same desired-materials
flow later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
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
from publisher.report import build_report, empty_counters
from publisher.source import USED_KEYS, SourceClient, SourceSnapshot
from publisher.state import StateData, StateStore, empty_state, touch_successful_runs
from publisher.telegram_apply import ApplyOutcome, apply_telegram_texts, close_yesterday
from publisher.telegram_client import TelegramTextClient
from publisher.telegram_materials import (
    MONTHS_GENITIVE_FALLBACK,
    build_telegram_drafts,
    load_months_genitive,
    render_drafts,
)
from publisher.timectx import KYIV, RunContext, iso

REPO_ROOT = Path(__file__).resolve().parents[2]
TEXT_MODES = frozenset({"full", "dry-run", "telegram-only"})


@dataclass
class CoreRun:
    """Result of one core run (verification + optional Telegram texts)."""

    result: str
    report: dict[str, Any]
    snapshot: SourceSnapshot
    address_slices: dict[str, AddressSlice] = field(default_factory=dict)
    gpv_slices: dict[str, GpvSlice] = field(default_factory=dict)
    profile: Profile | None = None
    telegram_outcome: ApplyOutcome | None = None
    fatal_error: str | None = None


def _data_quality(
    address_slices: dict[str, AddressSlice], profile: Profile | None
) -> dict[str, Any] | None:
    non_verified: list[str] = []
    empty_houses: list[str] = []
    missing_profile: list[str] = []
    non_verified_count = 0
    empty_houses_count = 0
    missing_count = 0
    for model in address_slices.values():
        for event in model.events:
            if profile is not None and event.territory.settlement_id not in profile.settlements:
                missing_count += 1
                if len(missing_profile) < 10:
                    missing_profile.append(f"{event.event_uid} {event.territory.settlement}")
            for address in event.addresses:
                if address.address_status != "verified":
                    non_verified_count += 1
                    if len(non_verified) < 10:
                        non_verified.append(f"{event.event_uid} {address.street}")
                if not address.houses:
                    empty_houses_count += 1
                    if len(empty_houses) < 10:
                        empty_houses.append(f"{event.event_uid} {address.street}")
    quality: dict[str, Any] = {}
    if non_verified_count:
        quality["non_verified_addresses"] = {"count": non_verified_count, "examples": non_verified}
    if empty_houses_count:
        quality["empty_houses_addresses"] = {"count": empty_houses_count, "examples": empty_houses}
    if missing_count:
        quality["missing_profile_settlements"] = {
            "count": missing_count,
            "examples": missing_profile,
        }
    return quality or None


def run_core(
    *,
    source: SourceClient,
    ctx: RunContext,
    mode: str,
    state_store: StateStore | None = None,
    write_state: bool = False,
    telegram_client: TelegramTextClient | None = None,
    config: dict[str, Any] | None = None,
    finished_at: datetime | None = None,
    months: tuple[str, ...] | None = None,
) -> CoreRun:
    """Verify sources, build models, optionally publish Telegram texts, report.

    ``dry-run`` plans text actions without any client calls or state writes.
    """
    finished = finished_at or datetime.now(KYIV)
    run_config = config or {}
    try:
        snapshot = source.collect(ctx)
    except (SourceUnavailable, SchemaInvalid) as exc:
        report = build_report(
            run_id=ctx.run_id(),
            started_at=ctx.now,
            finished_at=finished,
            mode=mode,
            result="failed",
            snapshot=SourceSnapshot(),
            profile_error=str(exc),
            config=run_config,
        )
        return CoreRun(
            result="failed",
            report=report,
            snapshot=SourceSnapshot(),
            fatal_error=str(exc),
        )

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

    state_data: StateData | None = None
    if state_store is not None:
        try:
            state_data = state_store.read()
        except PublisherError as exc:
            result = "failed"
            fatal_error = f"state: {exc}"
    elif mode in TEXT_MODES:
        state_data = empty_state()

    telegram_outcome: ApplyOutcome | None = None
    if state_data is not None and mode in TEXT_MODES:
        dry = mode == "dry-run" or telegram_client is None
        if mode == "dry-run" or telegram_client is not None:
            # Day rollover first: restore yesterday's full journal texts and
            # freeze them as history before creating today's materials.
            if state_data.get("last_rotation_date") != ctx.today.isoformat():
                closing = close_yesterday(
                    state=state_data, client=telegram_client, ctx=ctx, dry_run=dry
                )
                telegram_outcome = closing
                if not dry and not closing.frozen and not closing.unknown:
                    state_data["last_rotation_date"] = ctx.today.isoformat()
            resolved_months = months or load_months_genitive(REPO_ROOT / "design" / "design.json")
            drafts = build_telegram_drafts(
                snapshot=snapshot,
                address_slices=address_slices,
                profile=profile,
                ctx=ctx,
                months=resolved_months or MONTHS_GENITIVE_FALLBACK,
            )
            desired = render_drafts(drafts)
            applied = apply_telegram_texts(
                desired=desired,
                state=state_data,
                client=telegram_client,
                ctx=ctx,
                profile=profile,
                dry_run=dry,
            )
            if telegram_outcome is None:
                telegram_outcome = applied
            else:
                telegram_outcome.created += applied.created
                telegram_outcome.edited += applied.edited
                telegram_outcome.deleted += applied.deleted
                telegram_outcome.skipped += applied.skipped
                telegram_outcome.frozen.extend(applied.frozen)
                telegram_outcome.unknown.extend(applied.unknown)
            if telegram_outcome.unknown and result == "ok":
                result = "partial"

    if write_state and state_store is not None and state_data is not None and fatal_error is None:
        try:
            usable_keys = [k for k in USED_KEYS if snapshot.datasets[k].usable]
            touch_successful_runs(state_data, iso(ctx.now), usable_keys)
            state_store.write(state_data)
        except PublisherError as exc:
            result = "failed"
            fatal_error = f"state: {exc}"

    outputs = {
        "telegram": telegram_outcome.telegram_counters() if telegram_outcome else empty_counters(),
        "facebook": empty_counters(),
        "feed": empty_counters(),
    }
    report = build_report(
        run_id=ctx.run_id(),
        started_at=ctx.now,
        finished_at=finished,
        mode=mode,
        result=result,
        snapshot=snapshot,
        profile_error=profile_error,
        config=run_config,
        outputs=outputs,
        frozen_materials=list(telegram_outcome.frozen) if telegram_outcome else [],
        unknown_outcomes=list(telegram_outcome.unknown) if telegram_outcome else [],
        data_quality=_data_quality(address_slices, profile),
    )
    return CoreRun(
        result=result,
        report=report,
        snapshot=snapshot,
        address_slices=address_slices,
        gpv_slices=gpv_slices,
        profile=profile,
        telegram_outcome=telegram_outcome,
        fatal_error=fatal_error,
    )
