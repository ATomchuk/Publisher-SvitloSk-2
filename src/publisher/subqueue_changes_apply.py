"""Apply subqueue mass-change batches to Telegram and Facebook.

Traceability: REQ-OPS-011.

Rules (mirroring :mod:`publisher.stats_digest_apply`):

* each batch is persisted with its exact ``messages`` for both channels so a
  partial-channel retry always sends the same text even after ``changes.json``
  rotates;
* a write-ahead ``in_flight`` intent is persisted atomically before every
  visible creation call (``send_message`` / ``create_post``);
* an ambiguous creation outcome (timeout/transport loss) is marked
  ``unknown_outcome`` and is never resent automatically;
* a definitive channel error leaves that channel ``null`` so the next run
  retries only the missing channel;
* ``dry_run`` sends no posts, sends no alerts and writes no state.
"""

from __future__ import annotations

import hashlib
import html
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from publisher.errors import PublisherError
from publisher.facebook_client import FacebookClient, FacebookUnknownOutcome
from publisher.messages import msg
from publisher.subqueue_changes_state import (
    add_alert_key,
    alert_key_sent,
    write_subqueue_changes_state,
)
from publisher.telegram_client import TelegramTextClient, TelegramUnknownOutcome

CHANNELS: tuple[str, ...] = ("telegram", "facebook")
UNKNOWN_OUTCOME = "unknown_outcome"


@dataclass
class BatchApplyOutcome:
    """Result of applying one batch record to configured channels."""

    status: str = "published"
    channels: dict[str, dict[str, Any]] = field(default_factory=dict)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    state_changed: bool = False
    published_any: bool = False
    error: str | None = None


def configured_channels(
    telegram_client: TelegramTextClient | None,
    facebook_client: FacebookClient | None,
) -> tuple[str, ...]:
    """Return channels with configured clients in publish order."""
    result: list[str] = []
    if telegram_client is not None:
        result.append("telegram")
    if facebook_client is not None:
        result.append("facebook")
    return tuple(result)


def _remote_id(entry: Any) -> str | None:
    if not isinstance(entry, Mapping):
        return None
    rid = entry.get("remote_id")
    if isinstance(rid, str) and rid:
        return rid
    return None


def _is_unknown(entry: Any) -> bool:
    return (
        isinstance(entry, Mapping)
        and entry.get("status") == UNKNOWN_OUTCOME
        and entry.get("remote_id") is None
    )


def _record_status(record: Mapping[str, Any], configured: tuple[str, ...]) -> str:
    if any(_is_unknown(record.get(channel)) for channel in CHANNELS):
        return UNKNOWN_OUTCOME
    if configured and all(_remote_id(record.get(channel)) is not None for channel in configured):
        return "published"
    return "partial"


def _advance_last_reference_version(state: dict[str, Any], reference_version: str) -> bool:
    current = state.get("last_reference_version")
    if not isinstance(current, str) or reference_version > current:
        state["last_reference_version"] = reference_version
        return True
    return False


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def alert_text(
    category: str,
    *,
    target: str,
    detail: str,
    run_id: str,
) -> str:
    """Render an HTML-escaped admin Telegram alert for subqueue changes."""
    label = msg(f"subqueue_changes.alerts.labels.{category}")
    lines = [
        html.escape(msg("subqueue_changes.alerts.header")),
        html.escape(msg("subqueue_changes.alerts.item", label=label, target=target)),
        html.escape(msg("subqueue_changes.alerts.detail", detail=detail)),
        html.escape(msg("subqueue_changes.alerts.run", run_id=run_id)),
    ]
    return "\n".join(lines)


def dispatch_alert(
    *,
    state: dict[str, Any],
    alert_client: TelegramTextClient | None,
    key: str,
    category: str,
    text: str,
    dry_run: bool,
) -> dict[str, Any]:
    """Send a deduplicated admin alert (best-effort; never raises)."""
    if alert_key_sent(state, key):
        return {"key": key, "category": category, "status": "deduped"}
    if dry_run:
        return {"key": key, "category": category, "status": "would_send"}
    if alert_client is None:
        return {"key": key, "category": category, "status": "not_configured"}
    try:
        alert_client.send_message(text)
    except PublisherError as exc:
        return {"key": key, "category": category, "status": "failed", "error": str(exc)[:200]}
    add_alert_key(state, key)
    return {"key": key, "category": category, "status": "sent"}


def _persist(state: dict[str, Any], state_path: Path) -> str | None:
    try:
        write_subqueue_changes_state(state_path, state)
    except (PublisherError, OSError) as exc:
        return f"state_write: {exc}"
    return None


def channel_view(
    record: Mapping[str, Any] | None,
    *,
    configured: tuple[str, ...],
    dry_run: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build a serializable per-channel status dict for the run report."""
    view: dict[str, dict[str, Any]] = {}
    for channel in CHANNELS:
        entry = record.get(channel) if isinstance(record, Mapping) else None
        if _is_unknown(entry):
            assert isinstance(entry, Mapping)
            view[channel] = {
                "state": UNKNOWN_OUTCOME,
                "remote_id": None,
                "unknown_at": entry.get("unknown_at"),
            }
        elif (rid := _remote_id(entry)) is not None and isinstance(entry, Mapping):
            view[channel] = {
                "state": "already_published",
                "remote_id": rid,
                "published_at": entry.get("published_at"),
            }
        elif channel not in configured:
            view[channel] = {"state": "not_configured", "remote_id": None}
        elif dry_run:
            view[channel] = {"state": "dry_run", "remote_id": None}
        else:
            view[channel] = {"state": "pending", "remote_id": None}
    return view


def recover_in_flight_intents(
    state: dict[str, Any],
    state_path: Path,
    *,
    configured: tuple[str, ...],
    now_iso: str,
    run_id: str,
    dry_run: bool,
    alert_client: TelegramTextClient | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """Resolve any persisted write-ahead ``in_flight`` intents on startup.

    Returns ``(recovered_items, alerts, error)``.
    """
    publications = state.get("publications")
    if not isinstance(publications, list):
        return [], [], None

    recovered_items: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []

    for record in publications:
        if not isinstance(record, dict):
            continue
        intent = record.get("in_flight")
        if not isinstance(intent, dict):
            continue
        channel = intent.get("channel")
        batch_id = str(record.get("batch_id", ""))
        ref = str(record.get("reference_version", ""))
        if channel not in CHANNELS:
            continue

        if _remote_id(record.get(channel)) is not None:
            if not dry_run:
                record.pop("in_flight", None)
                record["status"] = _record_status(record, configured)
                err = _persist(state, state_path)
                if err is not None:
                    return recovered_items, alerts, err
            continue

        if not dry_run:
            record[channel] = {
                "remote_id": None,
                "status": UNKNOWN_OUTCOME,
                "unknown_at": now_iso,
            }
            record.pop("in_flight", None)
            record["status"] = _record_status(record, configured)
            alert_key = f"subqueue_changes:unknown:{batch_id}:{channel}"
            text = alert_text(
                "unknown_outcome",
                target=batch_id,
                detail=msg("subqueue_changes.alerts.unknown_outcome", channel=channel),
                run_id=run_id,
            )
            alert_result = dispatch_alert(
                state=state,
                alert_client=alert_client,
                key=alert_key,
                category="unknown_outcome",
                text=text,
                dry_run=False,
            )
            alerts.append(alert_result)
            err = _persist(state, state_path)
            if err is not None:
                return recovered_items, alerts, err

        recovered_items.append(
            {
                "batch_id": batch_id,
                "reference_version": ref,
                "item_keys": list(record.get("item_keys") or []),
                "state": UNKNOWN_OUTCOME,
                "reason": (
                    f"unresolved in_flight intent for {channel}; "
                    "marked unknown_outcome, manual review required; not resent"
                ),
                "channels": channel_view(record, configured=configured, dry_run=dry_run),
            }
        )

    return recovered_items, alerts, None


def apply_batch(
    record: dict[str, Any],
    state: dict[str, Any],
    state_path: Path,
    *,
    configured: tuple[str, ...],
    now_iso: str,
    run_id: str,
    telegram_client: TelegramTextClient | None,
    facebook_client: FacebookClient | None,
    alert_client: TelegramTextClient | None,
) -> BatchApplyOutcome:
    """Publish a batch record's remaining channels (live runs only)."""
    outcome = BatchApplyOutcome()
    batch_id = str(record["batch_id"])
    ref = str(record["reference_version"])
    source_sha = str(record["source_sha256"])
    messages = record["messages"]

    if not configured:
        outcome.status = "failed"
        outcome.error = "no_channels"
        outcome.channels = channel_view(record, configured=())
        return outcome

    had_error = False
    for channel in configured:
        entry = record.get(channel)
        if _remote_id(entry) is not None or _is_unknown(entry):
            continue

        record["in_flight"] = {
            "channel": channel,
            "started_at": now_iso,
            "run_id": run_id,
            "batch_id": batch_id,
            "source_sha256": source_sha,
        }
        write_err = _persist(state, state_path)
        if write_err is not None:
            record.pop("in_flight", None)
            outcome.status = "failed"
            outcome.error = write_err
            outcome.channels = channel_view(record, configured=configured)
            return outcome

        try:
            if channel == "telegram":
                assert telegram_client is not None
                remote_id = telegram_client.send_message(str(messages["telegram"]))
            else:
                assert facebook_client is not None
                remote_id = facebook_client.create_post(str(messages["facebook"]), [])
        except (TelegramUnknownOutcome, FacebookUnknownOutcome):
            record[channel] = {
                "remote_id": None,
                "status": UNKNOWN_OUTCOME,
                "unknown_at": now_iso,
            }
            record.pop("in_flight", None)
            record["status"] = _record_status(record, configured)
            outcome.state_changed = True
            had_error = True
            alert_key = f"subqueue_changes:unknown:{batch_id}:{channel}"
            text = alert_text(
                "unknown_outcome",
                target=batch_id,
                detail=msg("subqueue_changes.alerts.unknown_outcome", channel=channel),
                run_id=run_id,
            )
            outcome.alerts.append(
                dispatch_alert(
                    state=state,
                    alert_client=alert_client,
                    key=alert_key,
                    category="unknown_outcome",
                    text=text,
                    dry_run=False,
                )
            )
            write_err = _persist(state, state_path)
            if write_err is not None:
                outcome.status = "failed"
                outcome.error = write_err
                outcome.channels = channel_view(record, configured=configured)
                return outcome
            continue
        except PublisherError as exc:
            record.pop("in_flight", None)
            record["status"] = _record_status(record, configured)
            had_error = True
            err_msg = str(exc)[:200] or msg("subqueue_changes.alerts.unknown_error")
            alert_key = (
                f"subqueue_changes:channel_failed:{batch_id}:{channel}:{_short_hash(err_msg)}"
            )
            text = alert_text(
                "channel_failed",
                target=batch_id,
                detail=msg(
                    "subqueue_changes.alerts.channel_failed",
                    channel=channel,
                    error=err_msg,
                ),
                run_id=run_id,
            )
            outcome.alerts.append(
                dispatch_alert(
                    state=state,
                    alert_client=alert_client,
                    key=alert_key,
                    category="channel_failed",
                    text=text,
                    dry_run=False,
                )
            )
            write_err = _persist(state, state_path)
            if write_err is not None:
                outcome.status = "failed"
                outcome.error = write_err
                outcome.channels = channel_view(record, configured=configured)
                return outcome
            continue

        record[channel] = {
            "remote_id": remote_id,
            "published_at": now_iso,
        }
        record.pop("in_flight", None)
        if record.get("first_published_at") is None:
            record["first_published_at"] = now_iso
        record["status"] = _record_status(record, configured)
        _advance_last_reference_version(state, ref)
        outcome.published_any = True
        outcome.state_changed = True
        write_err = _persist(state, state_path)
        if write_err is not None:
            outcome.status = "failed"
            outcome.error = write_err
            outcome.channels = channel_view(record, configured=configured)
            return outcome

    final_status = _record_status(record, configured)
    outcome.channels = channel_view(record, configured=configured)
    if final_status == UNKNOWN_OUTCOME:
        outcome.status = UNKNOWN_OUTCOME
    elif had_error:
        outcome.status = "failed"
    else:
        outcome.status = final_status
    return outcome
