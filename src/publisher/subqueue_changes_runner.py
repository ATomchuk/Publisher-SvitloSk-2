"""Orchestrator for automated subqueue mass-change announcements.

Traceability: REQ-SRC-009, REQ-OPS-011.

``run_subqueue_changes`` is the entry point behind
``publisher subqueue-changes``: it loads the state journal, recovers any
unresolved write-ahead intents, retries partial batches for missing channels,
verifies ``data/subqueues/changes.json`` via the parser manifest, applies the
bootstrap cutoff, builds per-wave Telegram/Facebook text batches, and publishes
them idempotently.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from publisher.errors import StateCorrupt
from publisher.facebook_client import FacebookClient
from publisher.messages import msg
from publisher.subqueue_changes_apply import (
    UNKNOWN_OUTCOME,
    alert_text,
    apply_batch,
    channel_view,
    configured_channels,
    dispatch_alert,
    recover_in_flight_intents,
)
from publisher.subqueue_changes_materials import build_batches
from publisher.subqueue_changes_source import SubqueueChangesResult, SubqueueChangesSource
from publisher.subqueue_changes_state import (
    SUBQUEUE_CHANGES_STATE_FILENAME,
    create_batch_record,
    known_item_keys,
    load_subqueue_changes_state,
    write_subqueue_changes_state,
)
from publisher.telegram_client import TelegramTextClient
from publisher.timectx import KYIV, iso

REPORT_SCHEMA_VERSION = 1
REPORT_FILENAME = "subqueue-changes-report.json"
DEFAULT_MIN_REFERENCE_VERSION = "2027-01-01"


@dataclass
class SubqueueChangesRunResult:
    """Result of one ``subqueue-changes`` run."""

    report: dict[str, Any]
    exit_code: int


def _normalize_now(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=KYIV)
    return now.astimezone(KYIV)


def normalize_reference_version(value: str | None) -> str | None:
    """Validate an optional ``YYYY-MM-DD`` reference version (empty -> ``None``)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    parsed = date.fromisoformat(text)
    return parsed.isoformat()


def _report_target(report_out: Path | None, state_dir: Path, dry_run: bool) -> Path | None:
    if report_out is not None:
        return Path(report_out)
    if dry_run:
        return None
    return Path(state_dir) / REPORT_FILENAME


def _write_report(path: Path, report: dict[str, Any]) -> str | None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        return f"report_write: {exc}"
    return None


def _persist_state(state: dict[str, Any], state_path: Path) -> str | None:
    try:
        write_subqueue_changes_state(state_path, state)
    except (StateCorrupt, OSError) as exc:
        return f"state_write: {exc}"
    return None


def _has_pending_channel(record: dict[str, Any], configured: tuple[str, ...]) -> bool:
    return any(record.get(channel) is None for channel in configured)


def _aggregate_result(
    items: list[dict[str, Any]], *, dry_run: bool, fatal_error: str | None
) -> str:
    if fatal_error is not None:
        return "failed"
    states = [str(item.get("state", "failed")) for item in items]
    if any(state in ("failed", UNKNOWN_OUTCOME) for state in states):
        return "failed"
    if dry_run:
        return "dry_run"
    if "published" in states:
        return "ok"
    return "skipped"


def run_subqueue_changes(
    *,
    state_dir: Path,
    source: SubqueueChangesSource,
    now: datetime,
    dry_run: bool = False,
    force: bool = False,
    reference_version: str | None = None,
    min_reference_version: str | None = DEFAULT_MIN_REFERENCE_VERSION,
    telegram_client: TelegramTextClient | None = None,
    facebook_client: FacebookClient | None = None,
    alert_client: TelegramTextClient | None = None,
    report_out: Path | None = None,
) -> SubqueueChangesRunResult:
    """Execute one subqueue mass-changes announcement run."""
    now_kyiv = _normalize_now(now)
    now_iso = iso(now_kyiv)
    run_id = now_kyiv.strftime("%Y%m%dT%H%M%S%z")
    state_path = Path(state_dir) / SUBQUEUE_CHANGES_STATE_FILENAME
    configured = configured_channels(telegram_client, facebook_client)
    target_version = normalize_reference_version(reference_version)
    cutoff_version = normalize_reference_version(min_reference_version)

    items: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    skipped_bootstrap: list[str] = []
    source_info: dict[str, Any] = {
        "status": "unavailable",
        "sha256": None,
        "error": None,
        "latest_reference_version": None,
    }
    fatal_error: str | None = None

    def finalize(result_override: str | None = None) -> SubqueueChangesRunResult:
        result_label = result_override or _aggregate_result(
            items, dry_run=dry_run, fatal_error=fatal_error
        )
        report: dict[str, Any] = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "run_id": run_id,
            "generated_at": now_iso,
            "dry_run": dry_run,
            "force": force,
            "reference_version": target_version,
            "min_reference_version": cutoff_version,
            "configured_channels": list(configured),
            "result": result_label,
            "fatal_error": fatal_error,
            "source": source_info,
            "skipped_bootstrap_versions": skipped_bootstrap,
            "items": items,
            "alerts": alerts,
        }
        report_path = _report_target(report_out, Path(state_dir), dry_run)
        if report_path is not None:
            rep_err = _write_report(report_path, report)
            if rep_err is not None:
                report["report_error"] = rep_err
        exit_code = 0 if result_label in ("ok", "skipped", "dry_run") else 1
        return SubqueueChangesRunResult(report=report, exit_code=exit_code)

    # 1. Load state (fail-closed on corrupt journal).
    try:
        state = load_subqueue_changes_state(state_path)
    except StateCorrupt as exc:
        fatal_error = f"state_corrupt: {exc}"
        if not dry_run and alert_client is not None:
            text = alert_text(
                "state_corrupt",
                target=SUBQUEUE_CHANGES_STATE_FILENAME,
                detail=msg("subqueue_changes.alerts.state_corrupt", error=str(exc)),
                run_id=run_id,
            )
            try:
                alert_client.send_message(text)
                alerts.append(
                    {"key": "state_corrupt", "category": "state_corrupt", "status": "sent"}
                )
            except Exception as send_exc:  # noqa: BLE001 - best-effort alert
                alerts.append(
                    {
                        "key": "state_corrupt",
                        "category": "state_corrupt",
                        "status": "failed",
                        "error": str(send_exc)[:200],
                    }
                )
        return finalize("failed")

    # 2. Recover any unresolved write-ahead intents from prior runs.
    recovered, recovery_alerts, recovery_err = recover_in_flight_intents(
        state,
        state_path,
        configured=configured,
        now_iso=now_iso,
        run_id=run_id,
        dry_run=dry_run,
        alert_client=alert_client,
    )
    items.extend(recovered)
    alerts.extend(recovery_alerts)
    if recovery_err is not None:
        fatal_error = recovery_err
        return finalize("failed")

    # 3. Retry existing partial batches (using persisted exact message texts).
    existing_publications = list(state.get("publications") or [])
    for record in existing_publications:
        if not isinstance(record, dict):
            continue
        if record.get("status") != "partial":
            continue
        if not _has_pending_channel(record, configured):
            continue
        batch_id = str(record.get("batch_id", ""))
        ref = str(record.get("reference_version", ""))
        if dry_run:
            items.append(
                {
                    "batch_id": batch_id,
                    "reference_version": ref,
                    "item_keys": list(record.get("item_keys") or []),
                    "state": "dry_run",
                    "reason": "existing_partial_retry",
                    "would_publish": True,
                    "channels": channel_view(record, configured=configured, dry_run=True),
                    "messages": dict(record.get("messages") or {}),
                }
            )
            continue
        outcome = apply_batch(
            record,
            state,
            state_path,
            configured=configured,
            now_iso=now_iso,
            run_id=run_id,
            telegram_client=telegram_client,
            facebook_client=facebook_client,
            alert_client=alert_client,
        )
        alerts.extend(outcome.alerts)
        items.append(
            {
                "batch_id": batch_id,
                "reference_version": ref,
                "item_keys": list(record.get("item_keys") or []),
                "state": outcome.status,
                "reason": "existing_partial_retry",
                "channels": outcome.channels,
                "error": outcome.error,
            }
        )
        if outcome.error and outcome.error.startswith("state_write:"):
            fatal_error = outcome.error
            return finalize("failed")

    # 4. Fetch & verify subqueues/changes.json.
    try:
        dataset = source.fetch()
    except Exception as exc:  # noqa: BLE001 - fail-closed on unexpected source errors
        dataset = SubqueueChangesResult(error=f"source: {exc.__class__.__name__}: {exc}")

    source_info["status"] = dataset.status
    source_info["sha256"] = dataset.sha256
    source_info["error"] = dataset.error
    payload = dataset.payload if isinstance(dataset.payload, dict) else None
    if payload is not None:
        source_info["latest_reference_version"] = payload.get("latest_reference_version")

    if dataset.error is not None:
        fatal_error = dataset.error
        alert_key = f"subqueue_changes:source:{dataset.error[:80]}"
        text = alert_text(
            "source",
            target="subqueues/changes",
            detail=dataset.error,
            run_id=run_id,
        )
        alert_result = dispatch_alert(
            state=state,
            alert_client=alert_client,
            key=alert_key,
            category="source",
            text=text,
            dry_run=dry_run,
        )
        alerts.append(alert_result)
        if not dry_run and alert_result["status"] == "sent":
            write_err = _persist_state(state, state_path)
            if write_err is not None:
                fatal_error = write_err
        return finalize("failed")

    if dataset.status == "waiting":
        return finalize()

    if dataset.status != "ok" or payload is None:
        fatal_error = f"unconfirmed_status: {dataset.status}"
        alert_key = f"subqueue_changes:status:{dataset.status}"
        text = alert_text(
            "source",
            target="subqueues/changes",
            detail=fatal_error,
            run_id=run_id,
        )
        alert_result = dispatch_alert(
            state=state,
            alert_client=alert_client,
            key=alert_key,
            category="source",
            text=text,
            dry_run=dry_run,
        )
        alerts.append(alert_result)
        if not dry_run and alert_result["status"] == "sent":
            write_err = _persist_state(state, state_path)
            if write_err is not None:
                fatal_error = write_err
        return finalize("failed")

    # 5. Build batches from unseen mass_changes groups.
    known_keys = known_item_keys(state)
    batches, skipped_bootstrap = build_batches(
        payload,
        known_keys=known_keys,
        min_reference_version=cutoff_version,
        reference_version=target_version,
        force=force,
    )

    if not batches:
        return finalize()

    assert dataset.sha256 is not None
    # 6. Apply each new batch.
    for batch in batches:
        if dry_run:
            items.append(
                {
                    "batch_id": batch.batch_id,
                    "reference_version": batch.reference_version,
                    "item_keys": list(batch.item_keys),
                    "group_count": batch.group_count,
                    "state": "dry_run",
                    "would_publish": True,
                    "channels": channel_view(None, configured=configured, dry_run=True),
                    "messages": {
                        "telegram": batch.telegram_text,
                        "facebook": batch.facebook_text,
                    },
                }
            )
            continue

        if not configured:
            fatal_error = "no_channels"
            items.append(
                {
                    "batch_id": batch.batch_id,
                    "reference_version": batch.reference_version,
                    "item_keys": list(batch.item_keys),
                    "group_count": batch.group_count,
                    "state": "failed",
                    "error": "no_channels",
                    "channels": channel_view(None, configured=()),
                }
            )
            return finalize("failed")

        record = create_batch_record(
            state,
            batch_id=batch.batch_id,
            reference_version=batch.reference_version,
            item_keys=batch.item_keys,
            source_sha256=dataset.sha256,
            telegram_text=batch.telegram_text,
            facebook_text=batch.facebook_text,
        )
        outcome = apply_batch(
            record,
            state,
            state_path,
            configured=configured,
            now_iso=now_iso,
            run_id=run_id,
            telegram_client=telegram_client,
            facebook_client=facebook_client,
            alert_client=alert_client,
        )
        alerts.extend(outcome.alerts)
        items.append(
            {
                "batch_id": batch.batch_id,
                "reference_version": batch.reference_version,
                "item_keys": list(batch.item_keys),
                "group_count": batch.group_count,
                "state": outcome.status,
                "channels": outcome.channels,
                "error": outcome.error,
            }
        )
        if outcome.error and outcome.error.startswith("state_write:"):
            fatal_error = outcome.error
            return finalize("failed")

    return finalize()
