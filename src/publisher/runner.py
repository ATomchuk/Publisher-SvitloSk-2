"""Core run orchestration (TZ section 6.3) plus Telegram text publishing.

Step 1 built verification/models/report/state; step 2 adds Telegram text
materials (create/edit in place, splitting, status post). Photo materials
(step 3) and the data feed (step 4) plug into the same desired-materials
flow later.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from publisher.daylog import merge_day_log
from publisher.display_feed import (
    DISPLAY_TODAY_KEY,
    DISPLAY_TOMORROW_KEY,
    build_display,
    display_alert_keys,
    read_existing_display,
    write_display,
)
from publisher.errors import PublisherError, SchemaInvalid, SourceUnavailable
from publisher.facebook_apply import (
    FacebookOutcome,
    apply_facebook,
    finalize_day_facebook,
    retry_pending_cleanup,
)
from publisher.facebook_client import FacebookClient
from publisher.facebook_materials import build_facebook_desireds
from publisher.feed import (
    FEED_MATERIAL_KEY,
    build_daily,
    feed_alert_keys,
    read_existing_daily,
    read_existing_daily_bytes,
    read_existing_meta,
    write_feed,
)
from publisher.history import (
    HISTORY_RETENTION_DAYS,
    apply_retention,
    archive_legacy_records,
    write_journal,
)
from publisher.model import (
    AddressSlice,
    GpvSlice,
    Profile,
    parse_address_slice,
    parse_gpv_slice,
    parse_profile,
    parse_subqueue_tree,
)
from publisher.photo_materials import build_photo_desireds
from publisher.report import build_report, empty_counters
from publisher.source import USED_KEYS, SourceClient, SourceSnapshot
from publisher.state import StateData, StateStore, empty_state, touch_successful_runs
from publisher.telegram_apply import (
    ApplyOutcome,
    apply_telegram_photos,
    apply_telegram_texts,
    close_yesterday,
)
from publisher.telegram_client import TelegramTextClient
from publisher.telegram_materials import (
    MONTHS_GENITIVE_FALLBACK,
    build_telegram_drafts,
    load_months_genitive,
    render_drafts,
)
from publisher.timectx import KYIV, RunContext, iso, parse_dt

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
    facebook_outcome: FacebookOutcome | None = None
    feed_action: str | None = None
    display_actions: dict[str, str] | None = None
    fatal_error: str | None = None


def _is_misordered(state: StateData, ordered_keys: list[str]) -> bool:
    """True when existing post ids violate the desired chronological order."""
    records = {
        str(m.get("material_key")): m for m in state.get("materials", []) if isinstance(m, dict)
    }
    remote_ids: list[int] = []
    for key in ordered_keys:
        remote = records.get(key, {}).get("remote_id")
        if isinstance(remote, str) and remote.isdigit():
            remote_ids.append(int(remote))
    return any(a >= b for a, b in zip(remote_ids, remote_ids[1:], strict=False))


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


def _source_data_age(snapshot: SourceSnapshot, ctx: RunContext) -> int:
    """Age of the parser manifest in seconds (0 when unknown or in the future)."""
    parsed = parse_dt(snapshot.manifest_generated_at)
    if parsed is None:
        return 0
    return max(int((ctx.now - parsed).total_seconds()), 0)


def _merge_facebook(target: FacebookOutcome, source: FacebookOutcome) -> None:
    """Add counters and problem lists of one Facebook pass into another."""
    target.created += source.created
    target.edited += source.edited
    target.deleted += source.deleted
    target.skipped += source.skipped
    target.created_keys.extend(source.created_keys)
    target.frozen.extend(source.frozen)
    target.unknown.extend(source.unknown)
    target.warnings.extend(source.warnings)


def _purge_materials(
    state: StateData,
    *,
    predicate: Any,
    telegram_client: TelegramTextClient | None,
    facebook_client: FacebookClient | None,
    dry_run: bool,
) -> tuple[ApplyOutcome, int]:
    """Delete materials matching ``predicate``; returns (telegram outcome, fb count)."""
    outcome = ApplyOutcome()
    facebook_deleted = 0
    materials = state.get("materials")
    if not isinstance(materials, list):
        return outcome, facebook_deleted
    keep: list[Any] = []
    for record in list(materials):
        if not isinstance(record, dict) or not predicate(record):
            keep.append(record)
            continue
        channel = record.get("channel")
        key = str(record.get("material_key", ""))
        remote_id = record.get("remote_id")
        if dry_run:
            if channel == "telegram":
                outcome.deleted += 1
            elif channel == "facebook":
                facebook_deleted += 1
            keep.append(record)
            continue
        if channel == "telegram":
            if not isinstance(remote_id, str) or telegram_client is None:
                keep.append(record)
                continue
            try:
                telegram_client.delete_message(remote_id)
            except PublisherError as exc:
                record.update({"op_state": "cleanup_pending", "last_error": str(exc)[:300]})
                outcome.frozen.append(key)
                keep.append(record)
                continue
            outcome.deleted += 1
            continue
        if channel == "facebook":
            if not isinstance(remote_id, str) or facebook_client is None:
                keep.append(record)
                continue
            try:
                facebook_client.delete_post(remote_id)
            except PublisherError as exc:
                record.update({"op_state": "cleanup_pending", "last_error": str(exc)[:300]})
                outcome.frozen.append(key)
                keep.append(record)
                continue
            facebook_deleted += 1
            continue
        keep.append(record)
    if not dry_run:
        state["materials"] = keep
    return outcome, facebook_deleted


def _purge_rotation_leftovers(
    state: StateData,
    *,
    ctx: RunContext,
    telegram_client: TelegramTextClient | None,
    facebook_client: FacebookClient | None,
    dry_run: bool,
) -> tuple[ApplyOutcome, int]:
    """Remove yesterday's forecast materials that now carry today's target date.

    Before ADR-0002 the forecast set reused the day keys, so after rollover the
    previous forecast materials sit under today's target date. The new scheme
    creates today's set from scratch, therefore every material with today's
    target date is deleted (post removed, record dropped).
    """
    today = ctx.today.isoformat()
    return _purge_materials(
        state,
        predicate=lambda record: record.get("target_date") == today,
        telegram_client=telegram_client,
        facebook_client=facebook_client,
        dry_run=dry_run,
    )


def _purge_stale_forecasts(
    state: StateData,
    *,
    ctx: RunContext,
    telegram_client: TelegramTextClient | None,
    facebook_client: FacebookClient | None,
    dry_run: bool,
) -> tuple[ApplyOutcome, int]:
    """Delete forecast materials whose target date is today or already past.

    Legacy forecast posts (published before ADR-0002 under day keys) are not
    reachable by the rollover rule: a post for a day that has already ended
    keeps its old target date. This rule runs on every pass and cleans both
    channels, so an old "ПРОГНОЗ" post never stays on the page.
    """
    today = ctx.today.isoformat()

    def stale(record: dict[str, Any]) -> bool:
        key = str(record.get("material_key", ""))
        target = record.get("target_date")
        return ":forecast" in key and isinstance(target, str) and target <= today

    return _purge_materials(
        state,
        predicate=stale,
        telegram_client=telegram_client,
        facebook_client=facebook_client,
        dry_run=dry_run,
    )


def run_core(
    *,
    source: SourceClient,
    ctx: RunContext,
    mode: str,
    state_store: StateStore | None = None,
    write_state: bool = False,
    telegram_client: TelegramTextClient | None = None,
    facebook_client: FacebookClient | None = None,
    feed_dir: Path | None = None,
    rebuild_forecast: bool = False,
    rebuild_day: bool = False,
    config: dict[str, Any] | None = None,
    finished_at: datetime | None = None,
    months: tuple[str, ...] | None = None,
    history_dir: Path | None = None,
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
    elif mode in TEXT_MODES or mode == "facebook-only":
        state_data = empty_state()

    if state_data is not None and address_slices and mode != "dry-run":
        # ADR-0003: every verified slice feeds the cumulative day log.
        merge_day_log(state_data, address_slices=address_slices, ctx=ctx)
    resolved_months = months or load_months_genitive(REPO_ROOT / "design" / "design.json")

    telegram_outcome: ApplyOutcome | None = None
    facebook_outcome: FacebookOutcome | None = None
    facebook_build_frozen: list[str] = []
    graphics_frozen: list[str] = []
    rotation_facebook_deleted = 0
    stale_telegram_deleted = 0
    stale_facebook_deleted = 0
    stale_frozen: list[str] = []
    stale_unknown: list[str] = []
    rotation_due = (
        state_data is not None and state_data.get("last_rotation_date") != ctx.today.isoformat()
    )
    fb_rotation_outcome = FacebookOutcome()
    if state_data is not None and (mode in TEXT_MODES or mode == "facebook-only"):
        dry = mode == "dry-run" or telegram_client is None
        # ADR-0002 cleanup: forecast posts whose day is over must not decorate
        # the channel any longer. Runs on every pass, before the rollover.
        stale_outcome, stale_fb_count = _purge_stale_forecasts(
            state_data,
            ctx=ctx,
            telegram_client=telegram_client,
            facebook_client=facebook_client,
            dry_run=mode == "dry-run",
        )
        stale_telegram_deleted += stale_outcome.deleted
        stale_facebook_deleted += stale_fb_count
        stale_frozen.extend(stale_outcome.frozen)
        stale_unknown.extend(stale_outcome.unknown)
        if mode == "dry-run" or telegram_client is not None:

            def merge(outcome: ApplyOutcome) -> None:
                nonlocal telegram_outcome
                if telegram_outcome is None:
                    telegram_outcome = outcome
                    return
                telegram_outcome.created += outcome.created
                telegram_outcome.edited += outcome.edited
                telegram_outcome.deleted += outcome.deleted
                telegram_outcome.skipped += outcome.skipped
                telegram_outcome.frozen.extend(outcome.frozen)
                telegram_outcome.unknown.extend(outcome.unknown)
                telegram_outcome.created_keys.extend(outcome.created_keys)
                telegram_outcome.warnings.extend(outcome.warnings)

            # Day rollover first: restore yesterday's full journal texts and
            # freeze them as history before creating today's materials.
            if state_data.get("last_rotation_date") != ctx.today.isoformat():
                closing = close_yesterday(
                    state=state_data,
                    client=telegram_client,
                    ctx=ctx,
                    dry_run=dry,
                    profile=profile,
                    months=resolved_months,
                )
                merge(closing)
                purged, purged_facebook = _purge_rotation_leftovers(
                    state_data,
                    ctx=ctx,
                    telegram_client=telegram_client,
                    facebook_client=facebook_client,
                    dry_run=dry,
                )
                merge(purged)
                rotation_facebook_deleted += purged_facebook
                if not dry and not closing.frozen and not closing.unknown:
                    state_data["last_rotation_date"] = ctx.today.isoformat()

            if rebuild_day:
                # Manual full-day rebuild: delete today's and tomorrow's
                # materials so the normal apply recreates the whole set
                # fresh in the correct chronological order (cover first).
                rebuilt_day = ApplyOutcome()
                materials_list = state_data.get("materials")
                if isinstance(materials_list, list):
                    keep_day: list[Any] = []
                    for record in list(materials_list):
                        if not (
                            isinstance(record, dict)
                            and record.get("channel") == "telegram"
                            and isinstance(record.get("target_date"), str)
                            and record["target_date"] >= ctx.today.isoformat()
                        ):
                            keep_day.append(record)
                            continue
                        remote_id = record.get("remote_id")
                        if dry:
                            rebuilt_day.deleted += 1
                            keep_day.append(record)
                            continue
                        if isinstance(remote_id, str):
                            assert telegram_client is not None
                            try:
                                telegram_client.delete_message(remote_id)
                                rebuilt_day.deleted += 1
                            except PublisherError:
                                rebuilt_day.frozen.append(str(record.get("material_key", "")))
                                keep_day.append(record)
                    if not dry:
                        state_data["materials"] = keep_day
                merge(rebuilt_day)

            if rebuild_forecast:
                # Manual one-off: delete tomorrow's materials so the normal
                # apply below recreates them fresh in the correct order
                # (forecast cover before forecast texts), no successor marks.
                rebuilt = ApplyOutcome()
                materials_list = state_data.get("materials")
                if isinstance(materials_list, list):
                    keep: list[Any] = []
                    for record in list(materials_list):
                        if not (
                            isinstance(record, dict)
                            and record.get("channel") == "telegram"
                            and record.get("target_date") == ctx.tomorrow.isoformat()
                            and record.get("role") in {"summary", "city", "okrug", "cover", "gpv"}
                        ):
                            keep.append(record)
                            continue
                        key = str(record.get("material_key", ""))
                        remote_id = record.get("remote_id")
                        if dry:
                            rebuilt.deleted += 1
                            keep.append(record)
                            continue
                        if isinstance(remote_id, str):
                            assert telegram_client is not None
                            try:
                                telegram_client.delete_message(remote_id)
                                rebuilt.deleted += 1
                            except PublisherError:
                                rebuilt.frozen.append(key)
                                keep.append(record)
                    if not dry:
                        state_data["materials"] = keep
                merge(rebuilt)

            def apply_once() -> list[str]:
                nonlocal graphics_frozen
                existing_records = {
                    str(m.get("material_key")): m
                    for m in state_data.get("materials", [])
                    if isinstance(m, dict)
                }
                photos_all, graphics_frozen = build_photo_desireds(
                    snapshot=snapshot,
                    address_slices=address_slices,
                    gpv_slices=gpv_slices,
                    profile=profile,
                    ctx=ctx,
                    existing_records=existing_records,
                )
                cover_today_key = f"telegram:cover:{ctx.today.isoformat()}"
                cover_today = [p for p in photos_all if p.material_key == cover_today_key]
                rest_photos = [
                    p
                    for p in photos_all
                    if p.material_key != cover_today_key and p.role != "monitor_status"
                ]
                status_photos = [p for p in photos_all if p.role == "monitor_status"]

                drafts = build_telegram_drafts(
                    snapshot=snapshot,
                    address_slices=address_slices,
                    profile=profile,
                    ctx=ctx,
                    months=resolved_months or MONTHS_GENITIVE_FALLBACK,
                )
                desired = render_drafts(drafts)
                today_texts = [d for d in desired if d.target_date == ctx.today.isoformat()]
                tomorrow_texts = [d for d in desired if d.target_date == ctx.tomorrow.isoformat()]
                # The day summary normally lives in the cover caption; a separate
                # summary post exists only when the caption would overflow. Both
                # form the cover block, so the GPV chart goes right after it.
                summary_texts = [d for d in today_texts if d.role == "summary"]
                detail_texts = [d for d in today_texts if d.role != "summary"]
                gpv_today_photos = [
                    p
                    for p in rest_photos
                    if p.role == "gpv" and p.target_date == ctx.today.isoformat()
                ]
                forecast_photos = [p for p in rest_photos if p not in gpv_today_photos]
                # Normative channel order (INV-TEL-003, owner decision 2026-12-17):
                # cover (with today's outage list), today's GPV chart, city/okrug
                # details, the forecast set, and the service status post last.
                ordered_keys = (
                    [cover_today_key]
                    + [d.material_key for d in summary_texts]
                    + [p.material_key for p in gpv_today_photos]
                    + [d.material_key for d in detail_texts]
                    + [p.material_key for p in forecast_photos]
                    + [d.material_key for d in tomorrow_texts]
                    + [p.material_key for p in status_photos]
                )
                merge(
                    apply_telegram_photos(
                        desired=cover_today,
                        state=state_data,
                        client=telegram_client,
                        ctx=ctx,
                        dry_run=dry,
                    )
                )
                if summary_texts:
                    merge(
                        apply_telegram_texts(
                            desired=summary_texts,
                            state=state_data,
                            client=telegram_client,
                            ctx=ctx,
                            profile=profile,
                            dry_run=dry,
                            handle_orphans=False,
                        )
                    )
                merge(
                    apply_telegram_photos(
                        desired=gpv_today_photos,
                        state=state_data,
                        client=telegram_client,
                        ctx=ctx,
                        dry_run=dry,
                    )
                )
                merge(
                    apply_telegram_texts(
                        desired=detail_texts,
                        state=state_data,
                        client=telegram_client,
                        ctx=ctx,
                        profile=profile,
                        dry_run=dry,
                        handle_orphans=False,
                    )
                )
                merge(
                    apply_telegram_photos(
                        desired=forecast_photos,
                        state=state_data,
                        client=telegram_client,
                        ctx=ctx,
                        dry_run=dry,
                    )
                )
                merge(
                    apply_telegram_texts(
                        desired=tomorrow_texts,
                        state=state_data,
                        client=telegram_client,
                        ctx=ctx,
                        profile=profile,
                        dry_run=dry,
                        all_desired_keys={d.material_key for d in desired},
                        summary_merged=True,
                    )
                )
                forecast_created = any(
                    ctx.tomorrow.isoformat() in key
                    for key in (telegram_outcome.created_keys if telegram_outcome else [])
                )
                merge(
                    apply_telegram_photos(
                        desired=status_photos,
                        state=state_data,
                        client=telegram_client,
                        ctx=ctx,
                        dry_run=dry,
                        move_status_to_end=forecast_created,
                    )
                )
                return ordered_keys

            ordered_keys = apply_once()
            if not dry and telegram_client is not None and _is_misordered(state_data, ordered_keys):
                # Replacements/new posts broke the chronological order;
                # Telegram cannot move posts, so delete the whole set and
                # recreate it fresh in order — as often as changes require.
                rebuilt_auto = ApplyOutcome()
                materials_list = state_data.get("materials")
                if isinstance(materials_list, list):
                    keep_auto: list[Any] = []
                    for record in list(materials_list):
                        key = (
                            str(record.get("material_key", "")) if isinstance(record, dict) else ""
                        )
                        if key not in ordered_keys:
                            keep_auto.append(record)
                            continue
                        remote_id = record.get("remote_id") if isinstance(record, dict) else None
                        if isinstance(remote_id, str):
                            try:
                                telegram_client.delete_message(remote_id)
                                rebuilt_auto.deleted += 1
                            except PublisherError:
                                rebuilt_auto.frozen.append(key)
                                keep_auto.append(record)
                    state_data["materials"] = keep_auto
                merge(rebuilt_auto)
                if not rebuilt_auto.frozen:
                    apply_once()

            if telegram_outcome is not None and telegram_outcome.unknown and result == "ok":
                result = "partial"

        # ADR-0004: the Facebook day cycle mirrors Telegram — the closed day's
        # post is finalized from the day log and archived.
        if (
            rotation_due
            and state_data is not None
            and (facebook_client is not None or mode == "dry-run")
        ):
            fb_final = finalize_day_facebook(
                state=state_data,
                client=facebook_client,
                ctx=ctx,
                profile=profile,
                months=resolved_months,
                dry_run=mode == "dry-run",
            )
            if fb_final is not None:
                _merge_facebook(fb_rotation_outcome, fb_final)
        if rotation_due and state_data is not None and mode != "dry-run":
            # ADR-0006: legacy records become history, the operational window is
            # pruned, and the closed day is snapshotted outside state.json.
            yesterday_iso = (ctx.today - timedelta(days=1)).isoformat()
            archived_legacy = archive_legacy_records(state_data, ctx=ctx)
            retention = apply_retention(state_data, ctx=ctx, history_dir=history_dir)
            journal_path = (
                write_journal(state_data, date_iso=yesterday_iso, history_dir=history_dir)
                if history_dir is not None
                else None
            )
            run_config.setdefault("history", {}).update(
                {
                    "retention_days": HISTORY_RETENTION_DAYS,
                    "archived_legacy": archived_legacy,
                    "retention": retention,
                    "journal": journal_path.as_posix() if journal_path is not None else None,
                }
            )

        if mode in ("full", "dry-run", "facebook-only") and (
            facebook_client is not None or mode == "dry-run"
        ):
            existing_records = {
                str(m.get("material_key")): m
                for m in state_data.get("materials", [])
                if isinstance(m, dict)
            }
            fb_desireds, facebook_build_frozen = build_facebook_desireds(
                snapshot=snapshot,
                address_slices=address_slices,
                gpv_slices=gpv_slices,
                profile=profile,
                ctx=ctx,
                existing_records=existing_records,
                months=months
                or load_months_genitive(REPO_ROOT / "design" / "design.json")
                or MONTHS_GENITIVE_FALLBACK,
            )
            facebook_outcome = apply_facebook(
                desireds=fb_desireds,
                state=state_data,
                client=facebook_client,
                ctx=ctx,
                dry_run=mode == "dry-run" or facebook_client is None,
            )
            if facebook_client is not None and state_data is not None:
                retry_pending_cleanup(
                    state=state_data,
                    client=facebook_client,
                    outcome=fb_rotation_outcome,
                )
            if facebook_outcome.unknown and result == "ok":
                result = "partial"

    feed_counters = empty_counters()
    feed_frozen: list[str] = []
    feed_action = None
    display_actions: dict[str, str] | None = None
    if mode in ("full", "dry-run", "feed-only") and feed_dir is not None:
        try:
            existing_daily = read_existing_daily(feed_dir)
            existing_daily_bytes = read_existing_daily_bytes(feed_dir)
            existing_meta = read_existing_meta(feed_dir)
            if profile is None:
                raise PublisherError("community profile unavailable for the data feed")
            build = build_daily(
                snapshot=snapshot,
                address_slices=address_slices,
                profile=profile,
                ctx=ctx,
                existing_daily=existing_daily,
                existing_daily_bytes=existing_daily_bytes,
                existing_meta=existing_meta,
                run_id=ctx.run_id(),
                result=result,
                data_age_seconds=_source_data_age(snapshot, ctx),
                community_id=profile.community_id,
                community_name=profile.community_name,
            )
        except PublisherError as exc:
            feed_counters["skipped"] += 1
            feed_frozen.append(FEED_MATERIAL_KEY)
            feed_action = "frozen"
            if fatal_error is None:
                fatal_error = f"feed: {exc}"
            if result == "ok":
                result = "partial"
        else:
            feed_action = build.action
            if build.action in {"created", "edited"}:
                # Broken tomorrow / stale today must reach the admin alert.
                feed_frozen.extend(feed_alert_keys(build))
            if build.action == "frozen":
                feed_counters["skipped"] += 1
                feed_frozen.append(FEED_MATERIAL_KEY)
            elif build.action == "unchanged":
                feed_counters["skipped"] += 1
            elif build.action == "heartbeat":
                # meta.json is refreshed even though daily.json is untouched.
                feed_counters["edited"] += 1
                if mode != "dry-run":
                    write_feed(feed_dir, build)
            else:
                feed_counters[build.action] += 1
                if mode != "dry-run":
                    write_feed(feed_dir, build)

            if build.daily_bytes is not None and mode != "dry-run" and state_data is not None:
                materials = state_data.setdefault("materials", [])
                assert isinstance(materials, list)
                event_ids = [
                    event["id"]
                    for day in (build.daily or {}).get("days", [])
                    for locality in day.get("localities", [])
                    for event in locality.get("events", [])
                ]
                record = next(
                    (
                        m
                        for m in materials
                        if isinstance(m, dict) and m.get("material_key") == FEED_MATERIAL_KEY
                    ),
                    None,
                )
                new_record: dict[str, Any] = {
                    "material_key": FEED_MATERIAL_KEY,
                    "channel": "feed",
                    "target_date": None,
                    "role": "daily_contract",
                    "remote_id": None,
                    "content_hash": hashlib.sha256(build.daily_bytes).hexdigest(),
                    "source_datasets": [
                        "emergency/today",
                        "planned/today",
                        "emergency/tomorrow",
                        "planned/tomorrow",
                    ],
                    "event_uids": sorted(event_ids),
                    "first_published_at": (record or {}).get("first_published_at")
                    or ctx.now.isoformat(),
                    "last_edited_at": ctx.now.isoformat(),
                    "op_state": "active",
                    "last_error": None,
                    "cleanup_attempts": 0,
                }
                if record is None:
                    materials.append(new_record)
                else:
                    record.update(new_record)

        try:
            if profile is None:
                raise PublisherError("community profile unavailable for the display feed")
            existing_display_today = read_existing_display(feed_dir, "today")
            existing_display_tomorrow = read_existing_display(feed_dir, "tomorrow")
            subqueue_tree = (
                parse_subqueue_tree(snapshot.subqueue_tree)
                if snapshot.subqueue_tree is not None
                else None
            )
            display_build = build_display(
                snapshot=snapshot,
                address_slices=address_slices,
                profile=profile,
                ctx=ctx,
                existing_today=existing_display_today,
                existing_tomorrow=existing_display_tomorrow,
                subqueue_tree=subqueue_tree,
            )
        except PublisherError:
            feed_counters["skipped"] += 2
            feed_frozen.extend([DISPLAY_TODAY_KEY, DISPLAY_TOMORROW_KEY])
            display_actions = {"today": "frozen", "tomorrow": "frozen"}
            if result == "ok":
                result = "partial"
        else:
            display_actions = {
                "today": display_build.today.action,
                "tomorrow": display_build.tomorrow.action,
            }
            feed_frozen.extend(display_alert_keys(display_build))
            for slice_build in (display_build.today, display_build.tomorrow):
                if slice_build.action in {"created", "edited"}:
                    feed_counters[slice_build.action] += 1
                else:
                    feed_counters["skipped"] += 1
            if mode != "dry-run":
                write_display(feed_dir, display_build)

    if write_state and state_store is not None and state_data is not None and fatal_error is None:
        try:
            usable_keys = [k for k in USED_KEYS if snapshot.datasets[k].usable]
            touch_successful_runs(state_data, iso(ctx.now), usable_keys)
            state_store.write(state_data)
        except PublisherError as exc:
            result = "failed"
            fatal_error = f"state: {exc}"

    telegram_counters = (
        telegram_outcome.telegram_counters() if telegram_outcome else empty_counters()
    )
    telegram_counters["deleted"] += stale_telegram_deleted
    facebook_counters = facebook_outcome.counters() if facebook_outcome else empty_counters()
    facebook_counters["deleted"] += rotation_facebook_deleted + stale_facebook_deleted
    facebook_counters["created"] += fb_rotation_outcome.created
    facebook_counters["edited"] += fb_rotation_outcome.edited
    facebook_counters["deleted"] += fb_rotation_outcome.deleted
    facebook_counters["skipped"] += fb_rotation_outcome.skipped
    outputs = {
        "telegram": telegram_counters,
        "facebook": facebook_counters,
        "feed": feed_counters,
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
        frozen_materials=list(
            dict.fromkeys(
                graphics_frozen
                + facebook_build_frozen
                + feed_frozen
                + (list(telegram_outcome.frozen) if telegram_outcome else [])
                + (list(telegram_outcome.warnings) if telegram_outcome else [])
                + (list(facebook_outcome.frozen) if facebook_outcome else [])
                + (list(facebook_outcome.warnings) if facebook_outcome else [])
                + stale_frozen
                + fb_rotation_outcome.frozen
                + fb_rotation_outcome.warnings
            )
        ),
        unknown_outcomes=(
            (list(telegram_outcome.unknown) if telegram_outcome else [])
            + (list(facebook_outcome.unknown) if facebook_outcome else [])
            + stale_unknown
            + fb_rotation_outcome.unknown
        ),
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
        facebook_outcome=facebook_outcome,
        feed_action=feed_action,
        display_actions=display_actions,
        fatal_error=fatal_error,
    )
