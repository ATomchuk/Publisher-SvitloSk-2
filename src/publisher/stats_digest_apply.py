"""Apply verified statistical digests to Telegram and Facebook (plan stages 2.5, 4.2-4.4).

Traceability: REQ-STATS-003, REQ-STATS-004, REQ-STATS-005, INV-STATS-002, INV-STATS-003.

This module owns the *publication* half of the stats-digest pipeline: the
per-channel idempotency state machine, ``unknown_outcome`` handling, the
post-publication source-change record and the explicit ``--replace`` path.
Everything here assumes the caller (:mod:`publisher.stats_digest_runner`) has
already loaded a valid journal, fetched the source, passed the quality gate and
built the materials.

Rules implemented here
---------------------

* key is ``kind`` + ``period``; a confirmed channel ``remote_id`` is never sent
  again and a published post is never edited or deleted;
* an unknown creation outcome (timeout/transport loss) is persisted as
  ``{"remote_id": null, "status": "unknown_outcome", "unknown_at": ...}`` and is
  never resent automatically;
* a definitive channel failure leaves the channel ``null`` so the next run
  retries only the missing channel(s); the other channel is never repeated;
* the source revision/SHA changing after publication only appends to
  ``post_publish_changes`` and alerts once per changed revision/SHA (dedup keys
  live in ``alerts_sent``); the old post is untouched;
* ``--replace`` publishes the changed source as NEW posts and first archives the
  old ids in ``previous_remote_ids``; it never edits the old post;
* state is written after every channel outcome (atomic
  :func:`publisher.digest_state.write_digest_state`); dry-run writes nothing,
  posts nothing and sends nothing.
"""

from __future__ import annotations

import copy
import hashlib
import html
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from publisher.digest_state import (
    add_alert_key,
    alert_key_sent,
    ensure_publication,
    find_publication,
    write_digest_state,
)
from publisher.errors import PublisherError
from publisher.facebook_client import FacebookClient, FacebookUnknownOutcome
from publisher.messages import msg
from publisher.stats_source import StatsKind
from publisher.telegram_client import TelegramTextClient, TelegramUnknownOutcome

CHANNELS: tuple[str, ...] = ("telegram", "facebook")
TELEGRAM_SERIES_SLOTS: tuple[str, ...] = ("summary", "gpv", "outages", "okrugs")
UNKNOWN_OUTCOME = "unknown_outcome"
ALERT_CATEGORIES: tuple[str, ...] = (
    "gate",
    "monthly_overdue",
    "post_publish_change",
    "unknown_outcome",
    "channel_failed",
    "materials_error",
    "state_corrupt",
    "state_write_error",
)


@dataclass(frozen=True)
class TelegramPostMaterial:
    """One photo post (plus optional silent overflow text post) in a weekly series."""

    slot: str
    image_png: bytes
    caption: str
    disable_notification: bool = False
    followup_text: str | None = None


@dataclass(frozen=True)
class DigestMaterials:
    """Texts and rendered card(s) ready for publication."""

    title: str
    telegram_caption: str
    facebook_text: str
    image_png: bytes
    telegram_series: tuple[TelegramPostMaterial, ...] = ()
    facebook_images: tuple[bytes, ...] = ()


@dataclass
class ApplyOutcome:
    """Result of applying one verified digest to the journal and channels."""

    item_state: str = "already_published"
    reason: str | None = None
    channels: dict[str, dict[str, Any]] = field(default_factory=dict)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    state_changed: bool = False
    published_any: bool = False
    would_publish: bool = False
    post_publish_change: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class InFlightRecovery:
    """Result of resolving a persisted write-ahead intent at startup."""

    action: str = "none"  # none | confirmed | unknown_outcome
    channel: str | None = None
    slot: str | None = None
    alert_target: str | None = None
    alerts: list[dict[str, Any]] = field(default_factory=list)
    changed: bool = False
    state_changed: bool = False
    error: str | None = None
    revision: int | None = None
    source_sha256: str | None = None


# --------------------------------------------------------------------------- #
# Pure helpers (shared with the runner)
# --------------------------------------------------------------------------- #
def configured_channels(
    telegram_client: TelegramTextClient | None,
    facebook_client: FacebookClient | None,
) -> tuple[str, ...]:
    """Channels that have a client in this run, in publication order."""
    channels: list[str] = []
    if telegram_client is not None:
        channels.append("telegram")
    if facebook_client is not None:
        channels.append("facebook")
    return tuple(channels)


def _is_series(entry: Any) -> bool:
    return isinstance(entry, Mapping) and isinstance(entry.get("posts"), Mapping)


def _is_unknown(entry: Any) -> bool:
    if _is_series(entry):
        assert isinstance(entry, Mapping)
        posts = entry.get("posts")
        return isinstance(posts, Mapping) and any(
            _is_unknown(posts.get(slot)) for slot in _active_series_slots(posts)
        )
    return (
        isinstance(entry, Mapping)
        and entry.get("status") == UNKNOWN_OUTCOME
        and entry.get("remote_id") is None
    )


def _remote_id(entry: Any) -> str | None:
    """Confirmed remote id of one channel entry, or ``None``."""
    if not isinstance(entry, Mapping):
        return None
    if _is_series(entry):
        posts = entry.get("posts")
        if isinstance(posts, Mapping):
            return _series_remote_id(posts)
        return None
    remote_id = entry.get("remote_id")
    if isinstance(remote_id, str) and remote_id:
        return remote_id
    return None


def _active_series_slots(posts: Mapping[str, Any]) -> tuple[str, ...]:
    """Return canonical slot order, including optional ``gpv_followup`` when present."""
    if "gpv_followup" in posts:
        return ("summary", "gpv", "gpv_followup", "outages", "okrugs")
    return TELEGRAM_SERIES_SLOTS


def _series_remote_id(posts: Mapping[str, Any]) -> str | None:
    """First confirmed message id in canonical slot order."""
    for slot in _active_series_slots(posts):
        remote_id = _remote_id(posts.get(slot))
        if remote_id is not None:
            return remote_id
    return None


def _series_unknown_at(posts: Mapping[str, Any]) -> str | None:
    """Earliest unknown timestamp among unknown slots, if any."""
    timestamps: list[str] = []
    for slot in _active_series_slots(posts):
        item = posts.get(slot)
        if _is_unknown(item) and isinstance(item, Mapping):
            value = item.get("unknown_at")
            if isinstance(value, str) and value:
                timestamps.append(value)
    return min(timestamps) if timestamps else None


def _series_confirmed_at(posts: Mapping[str, Any]) -> str | None:
    """Latest confirmation timestamp of a fully confirmed series."""
    timestamps: list[str] = []
    for slot in _active_series_slots(posts):
        item = posts.get(slot)
        if isinstance(item, Mapping):
            value = item.get("published_at")
            if isinstance(value, str) and value:
                timestamps.append(value)
    return max(timestamps) if timestamps else None


def _derived_series_fields(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Derive a weekly Telegram series' bookkeeping fields from its slots.

    ``posts`` is the single source of truth: the stored series ``status`` does
    not influence any decision. ``remote_id`` is the first confirmed id in
    canonical slot order. ``published_at`` is kept when present and otherwise
    derived from the confirmed slots of a complete series. ``unknown_at`` is
    derived from unknown slots and cleared for non-unknown states.
    """
    posts = entry.get("posts")
    if not isinstance(posts, Mapping):
        return {}
    status = _series_summary_status(posts)
    stored_published_at = entry.get("published_at")
    if _is_channel_complete(entry):
        published_at = (
            stored_published_at
            if isinstance(stored_published_at, str) and stored_published_at
            else _series_confirmed_at(posts)
        )
    else:
        # A series that is no longer complete cannot claim full publication time.
        published_at = None
    return {
        "status": status,
        "remote_id": _series_remote_id(posts),
        "published_at": published_at,
        "unknown_at": _series_unknown_at(posts) if status == UNKNOWN_OUTCOME else None,
    }


def _normalized_series_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Copy of a series entry with all stored summary fields derived from slots."""
    posts = entry.get("posts")
    normalized = dict(entry)
    if isinstance(posts, Mapping):
        normalized["posts"] = posts
    normalized.update(_derived_series_fields(entry))
    return normalized


def _is_channel_complete(entry: Any) -> bool:
    """True when a channel entry (single post or weekly series) is fully published."""
    if _is_series(entry):
        assert isinstance(entry, Mapping)
        posts = entry.get("posts")
        if not isinstance(posts, Mapping):
            return False
        return all(_remote_id(posts.get(slot)) is not None for slot in _active_series_slots(posts))
    return _remote_id(entry) is not None


def _is_channel_pending(entry: Any) -> bool:
    """True when a channel still has unattempted posts and no unknown outcome."""
    return not _is_channel_complete(entry) and not _is_unknown(entry)


def _unknown_alert_targets(channel: str, entry: Any) -> list[str]:
    """Return exact alert target name(s) (e.g. ``telegram:gpv`` for a series slot)."""
    if _is_series(entry):
        assert isinstance(entry, Mapping)
        posts = entry.get("posts")
        if isinstance(posts, Mapping):
            targets = [
                f"{channel}:{slot}"
                for slot in _active_series_slots(posts)
                if _is_unknown(posts.get(slot))
            ]
            if targets:
                return targets
    return [channel]


def _in_flight_intent(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return a copy of the stored write-ahead intent, if any."""
    if not isinstance(record, Mapping):
        return None
    intent = record.get("in_flight")
    return dict(intent) if isinstance(intent, Mapping) else None


def _in_flight_target_name(channel: str, slot: str | None) -> str:
    return f"{channel}:{slot}" if slot else channel


def _in_flight_target(record: Mapping[str, Any], channel: str, slot: str | None) -> Any:
    """Return the channel/slot entry targeted by an intent, or ``None``."""
    if channel == "telegram" and slot is not None:
        entry = record.get("telegram")
        if not isinstance(entry, Mapping):
            return None
        posts = entry.get("posts")
        if not isinstance(posts, Mapping):
            return None
        return posts.get(slot)
    return record.get(channel)


def in_flight_target_confirmed(record: Mapping[str, Any] | None) -> bool:
    """True when an existing intent's target already carries a confirmed remote id."""
    intent = _in_flight_intent(record)
    if intent is None or record is None:
        return False
    channel = intent.get("channel")
    slot = intent.get("slot")
    if channel not in CHANNELS:
        return False
    target = _in_flight_target(
        record,
        channel,
        slot if isinstance(slot, str) and slot else None,
    )
    return isinstance(target, Mapping) and _remote_id(target) is not None


def _series_posts_view(
    posts: Mapping[str, Any],
    *,
    is_configured: bool,
    dry_run: bool,
) -> dict[str, dict[str, Any]]:
    view: dict[str, dict[str, Any]] = {}
    for slot in _active_series_slots(posts):
        item = posts.get(slot)
        if _is_unknown(item):
            assert isinstance(item, Mapping)
            view[slot] = {
                "state": UNKNOWN_OUTCOME,
                "remote_id": None,
                "unknown_at": item.get("unknown_at"),
            }
        elif (rid := _remote_id(item)) is not None and isinstance(item, Mapping):
            view[slot] = {
                "state": "already_published",
                "remote_id": rid,
                "published_at": item.get("published_at"),
            }
        elif not is_configured:
            view[slot] = {"state": "not_configured", "remote_id": None}
        elif dry_run:
            view[slot] = {"state": "dry_run", "remote_id": None}
        else:
            view[slot] = {"state": "pending", "remote_id": None}
    return view


def _archive_telegram_ids(entry: Any) -> str | dict[str, str | None] | None:
    if _is_series(entry):
        assert isinstance(entry, Mapping)
        posts = entry.get("posts")
        if isinstance(posts, Mapping):
            return {slot: _remote_id(posts.get(slot)) for slot in _active_series_slots(posts)}
    return _remote_id(entry)


def _series_summary_status(posts: Mapping[str, Any]) -> str:
    slots = _active_series_slots(posts)
    if any(_is_unknown(posts.get(slot)) for slot in slots):
        return UNKNOWN_OUTCOME
    if all(_remote_id(posts.get(slot)) is not None for slot in slots):
        return "published"
    return "partial"


def reconcile_publication_state(
    record: dict[str, Any] | None,
    state: dict[str, Any],
    kind: StatsKind,
    period: str,
    configured: tuple[str, ...],
    *,
    dry_run: bool = False,
) -> bool:
    """Normalize a stored publication in place from its Telegram series slots.

    The weekly Telegram series is the only existing structure whose summary
    fields can disagree with the per-slot truth. For every such series this
    function derives ``status``, ``remote_id``, ``published_at`` and
    ``unknown_at`` from ``posts`` (never from the stored summary), then
    recomputes ``record["status"]`` from the configured channels.

    When the recomputed record is ``published`` and the run is live,
    ``last_weekly``/``last_monthly`` is advanced. A ``dry_run`` call mutates
    only the supplied (detached) record for reporting and never advances the
    state markers. Returns ``True`` when a persisted field (or, live only, the
    last-period marker) changed; the caller persists the journal once.
    """
    if record is None:
        return False
    changed = False
    for channel in CHANNELS:
        entry = record.get(channel)
        if not _is_series(entry):
            continue
        assert isinstance(entry, dict)
        if not isinstance(entry.get("posts"), Mapping):
            continue
        for field_name, value in _derived_series_fields(entry).items():
            if entry.get(field_name) != value:
                entry[field_name] = value
                changed = True
    # With no configured channel (dry-run without credentials) there is no
    # meaningful completeness verdict; an unknown outcome always wins, though.
    has_unknown = any(_is_unknown(record.get(channel)) for channel in CHANNELS)
    if configured or has_unknown:
        new_status = _record_status(record, configured)
        if record.get("status") != new_status:
            record["status"] = new_status
            changed = True
        if new_status == "published" and not dry_run and _advance_last(state, kind, period):
            changed = True
    return changed


def recover_in_flight_intent(
    record: dict[str, Any] | None,
    state: dict[str, Any],
    state_path: Path,
    *,
    kind: StatsKind,
    period: str,
    configured: tuple[str, ...],
    now_iso: str,
    run_id: str,
    dry_run: bool,
    alert_client: TelegramTextClient | None,
) -> InFlightRecovery:
    """Resolve a persisted write-ahead intent before any publish decision.

    * target already confirmed (``remote_id`` present) → clear ``in_flight``,
      normalize the journal and continue;
    * otherwise → mark the single channel or the exact Telegram series slot as
      ``unknown_outcome`` (preserving earlier confirmed slots), clear
      ``in_flight``, send/dedup the ``unknown_outcome`` alert, persist once and
      return ``action="unknown_outcome"``. No channel is called.

    The function mutates ``record`` in place. For a dry run the caller passes a
    detached copy; nothing is written, alerted or advanced. On a live write
    failure the record is restored (intent stays in memory and on disk) and
    ``error`` is reported. Uses the intent's own revision/SHA for the alert
    key so a changed current source cannot lose the audit trail.
    """
    result = InFlightRecovery()
    if record is None:
        return result
    intent = _in_flight_intent(record)
    if intent is None:
        return result
    channel = intent.get("channel")
    raw_slot = intent.get("slot")
    slot = raw_slot if isinstance(raw_slot, str) and raw_slot else None
    if channel not in CHANNELS:
        result.error = f"in_flight: unsupported channel {channel!r}"
        return result
    revision = intent.get("revision")
    source_sha256 = intent.get("source_sha256")
    result.channel = channel
    result.slot = slot
    result.alert_target = _in_flight_target_name(channel, slot)
    result.revision = revision if isinstance(revision, int) and revision >= 1 else 1
    result.source_sha256 = source_sha256 if isinstance(source_sha256, str) else ""
    snapshot = copy.deepcopy(record)

    target = _in_flight_target(record, channel, slot)
    confirmed = isinstance(target, Mapping) and _remote_id(target) is not None
    if confirmed:
        result.action = "confirmed"
        del record["in_flight"]
    else:
        result.action = UNKNOWN_OUTCOME
        existing_unknown_at = (
            target.get("unknown_at")
            if isinstance(target, Mapping) and _is_unknown(target)
            else None
        )
        unknown_at = (
            existing_unknown_at
            if isinstance(existing_unknown_at, str) and existing_unknown_at
            else now_iso
        )
        unknown = {
            "remote_id": None,
            "status": UNKNOWN_OUTCOME,
            "unknown_at": unknown_at,
        }
        if channel == "telegram" and slot is not None:
            entry = record.get("telegram")
            if not isinstance(entry, dict) or not isinstance(entry.get("posts"), Mapping):
                entry = {
                    "status": "partial",
                    "remote_id": None,
                    "published_at": None,
                    "unknown_at": None,
                    "posts": {series_slot: None for series_slot in TELEGRAM_SERIES_SLOTS},
                }
                record["telegram"] = entry
            posts = entry["posts"]
            if not isinstance(posts, dict):
                posts = dict(posts)
                entry["posts"] = posts
            posts.setdefault(slot, None)
            posts[slot] = unknown
        else:
            record[channel] = unknown
        del record["in_flight"]

    changed = True
    if reconcile_publication_state(
        record,
        state,
        kind,
        period,
        configured,
        dry_run=dry_run,
    ):
        changed = True

    if result.action == UNKNOWN_OUTCOME:
        target_name = result.alert_target or channel
        key = unknown_outcome_alert_key(
            kind,
            period,
            target_name,
            result.revision,
            result.source_sha256,
        )
        text = alert_text(
            "unknown_outcome",
            kind=kind,
            period=period,
            detail=msg("stats_digest.alerts.unknown_outcome", channel=target_name),
            run_id=run_id,
        )
        result.alerts.append(
            dispatch_alert(
                state=state,
                alert_client=alert_client,
                key=key,
                category="unknown_outcome",
                text=text,
                dry_run=dry_run,
            )
        )

    result.changed = changed
    if not dry_run and changed:
        try:
            write_digest_state(state_path, state)
        except (PublisherError, OSError) as exc:
            record.clear()
            record.update(snapshot)
            result.error = f"state_write: {exc}"
            return result
        result.state_changed = True
    return result


def has_any_post(record: Mapping[str, Any] | None) -> bool:
    """True when at least one channel (or series slot) may hold a post."""
    if record is None:
        return False
    for channel in CHANNELS:
        entry = record.get(channel)
        if _is_series(entry):
            assert isinstance(entry, Mapping)
            posts = entry.get("posts")
            if isinstance(posts, Mapping) and any(val is not None for val in posts.values()):
                return True
        elif entry is not None:
            return True
    return False


def needs_materials(
    record: Mapping[str, Any] | None,
    *,
    revision: int,
    source_sha256: str,
    replace: bool,
    configured: tuple[str, ...],
) -> bool:
    """True when this run has to render texts/PNG to fulfil its plan.

    Mirrors the branches of :func:`apply_digest`: a fresh publication, a
    changed source with ``--replace``, a revision refresh before any post
    existed, or a catch-up of missing configured channels/slots all need
    materials; a pure post-publication observation or an already published run
    does not.
    """
    if record is None:
        return True
    same_source = (
        record.get("revision") == revision and record.get("source_sha256") == source_sha256
    )
    if not same_source:
        return replace or not has_any_post(record)
    return any(_is_channel_pending(record.get(channel)) for channel in configured)


def channel_view(
    record: Mapping[str, Any] | None,
    *,
    configured: tuple[str, ...],
    dry_run: bool = False,
) -> dict[str, dict[str, Any]]:
    """Report view of the stored channels before any action in this run."""
    view: dict[str, dict[str, Any]] = {}
    for channel in CHANNELS:
        entry = record.get(channel) if record is not None else None
        is_configured = channel in configured
        if _is_series(entry):
            assert isinstance(entry, Mapping)
            posts = entry.get("posts")
            assert isinstance(posts, Mapping)
            derived = _derived_series_fields(entry)
            derived_status = derived["status"]
            posts_view = _series_posts_view(posts, is_configured=is_configured, dry_run=dry_run)
            if derived_status == UNKNOWN_OUTCOME:
                channel_state = UNKNOWN_OUTCOME
            elif derived_status == "published":
                channel_state = "already_published"
            elif not is_configured:
                channel_state = "not_configured"
            elif dry_run:
                channel_state = "dry_run"
            else:
                channel_state = "partial"
            view[channel] = {
                "state": channel_state,
                "remote_id": derived["remote_id"],
                "published_at": derived["published_at"],
                "posts": posts_view,
            }
            if derived["unknown_at"] is not None:
                view[channel]["unknown_at"] = derived["unknown_at"]
            continue
        if _is_unknown(entry):
            assert isinstance(entry, Mapping)
            view[channel] = {
                "state": UNKNOWN_OUTCOME,
                "remote_id": None,
                "unknown_at": entry.get("unknown_at"),
            }
            continue
        remote_id = _remote_id(entry)
        if remote_id is not None and isinstance(entry, Mapping):
            view[channel] = {
                "state": "already_published",
                "remote_id": remote_id,
                "published_at": entry.get("published_at"),
            }
        elif not is_configured:
            view[channel] = {"state": "not_configured", "remote_id": None}
        elif dry_run:
            view[channel] = {"state": "dry_run", "remote_id": None}
        else:
            view[channel] = {"state": "pending", "remote_id": None}
    return view


# --------------------------------------------------------------------------- #
# Alert keys / texts / dispatch
# --------------------------------------------------------------------------- #
def _short_error(error: str) -> str:
    digest = hashlib.sha256(error.encode("utf-8", errors="replace")).hexdigest()
    return digest[:8]


def gate_alert_key(kind: str, period: str, source_sha256: str | None) -> str:
    """Dedup key for one integrity/gate failure condition."""
    return f"digest:gate:{kind}:{period}:{source_sha256 or 'nosha'}"


def monthly_overdue_alert_key(period: str) -> str:
    """Dedup key for the completion-deadline miss of one month."""
    return f"digest:monthly-overdue:{period}"


def post_change_alert_key(kind: str, period: str, revision: int, source_sha256: str) -> str:
    """Dedup key for one changed revision/SHA observed after publication."""
    return f"digest:post-publish-change:{kind}:{period}:r{revision}:{source_sha256[:16]}"


def unknown_outcome_alert_key(
    kind: str, period: str, channel: str, revision: int, source_sha256: str
) -> str:
    """Dedup key for one channel whose creation outcome is unknown."""
    return f"digest:unknown-outcome:{kind}:{period}:{channel}:r{revision}:{source_sha256[:16]}"


def channel_failure_alert_key(
    kind: str,
    period: str,
    channel: str,
    revision: int,
    source_sha256: str,
    error: str,
) -> str:
    """Dedup key for one definitive channel failure (retried next run)."""
    return (
        f"digest:channel-failed:{kind}:{period}:{channel}:"
        f"r{revision}:{source_sha256[:16]}:{_short_error(error)}"
    )


def materials_alert_key(kind: str, period: str, revision: int, source_sha256: str) -> str:
    """Dedup key for a text/render failure on one source revision."""
    return f"digest:materials-error:{kind}:{period}:r{revision}:{source_sha256[:16]}"


def _clip(text: str, limit: int = 700) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


def alert_text(
    category: str,
    *,
    kind: str,
    period: str,
    detail: str,
    run_id: str | None = None,
) -> str:
    """Build a concise admin alert (HTML-escaped for Telegram ``parse_mode=HTML``).

    All fixed wording comes from the ``stats_digest.alerts.*`` message catalog;
    only the dynamic diagnostic ``detail`` is passed through (HTML-escaped).
    """
    label = (
        msg(f"stats_digest.alerts.labels.{category}") if category in ALERT_CATEGORIES else category
    )
    lines = [
        msg("stats_digest.alerts.header"),
        msg(
            "stats_digest.alerts.item",
            label=html.escape(label),
            kind=html.escape(kind),
            period=html.escape(period),
        ),
        msg("stats_digest.alerts.detail", detail=html.escape(_clip(detail))),
    ]
    if run_id:
        lines.append(msg("stats_digest.alerts.run", run_id=html.escape(run_id)))
    return "\n".join(lines)


def dispatch_alert(
    *,
    state: dict[str, Any] | None,
    alert_client: TelegramTextClient | None,
    key: str | None,
    category: str,
    text: str,
    dry_run: bool,
) -> dict[str, Any]:
    """Send one admin alert at most once per ``key``.

    The dedup key is only recorded after a successful ``send_message`` call, so
    a failed or skipped alert is retried by the next run.  In dry-run the state
    is only read (never mutated) and the report status is ``would_send`` or
    ``deduped``.
    """
    record: dict[str, Any] = {"key": key, "category": category, "status": "", "text": text}
    if key is not None and state is not None and alert_key_sent(state, key):
        record["status"] = "deduped"
        return record
    if dry_run:
        record["status"] = "would_send"
        return record
    if alert_client is None:
        record["status"] = "not_configured"
        return record
    try:
        alert_client.send_message(text)
    except Exception as exc:  # noqa: BLE001 - an alert failure must never break the run
        record["status"] = "failed"
        record["error"] = f"{exc.__class__.__name__}: {_clip(str(exc), 160)}"
        return record
    if key is not None and state is not None:
        add_alert_key(state, key)
    record["status"] = "sent"
    return record


# --------------------------------------------------------------------------- #
# Publishing primitives
# --------------------------------------------------------------------------- #
def _record_status(record: Mapping[str, Any], configured: tuple[str, ...]) -> str:
    """Recompute the journal ``status`` from the per-channel entries."""
    if any(_is_unknown(record.get(channel)) for channel in CHANNELS):
        return UNKNOWN_OUTCOME
    if configured and all(_is_channel_complete(record.get(channel)) for channel in configured):
        return "published"
    return "partial"


def _advance_last(state: dict[str, Any], kind: StatsKind, period: str) -> bool:
    """Move ``last_weekly``/``last_monthly`` forward (never backwards)."""
    key = "last_weekly" if kind == "weekly" else "last_monthly"
    current = state.get(key)
    if not isinstance(current, str) or period > current:
        state[key] = period
        return True
    return False


def _publish_telegram_photo(
    client: Any,
    photo_bytes: bytes,
    caption: str,
    *,
    disable_notification: bool = False,
) -> tuple[str, str | None, str | None]:
    """Attempt one Telegram photo post; return ``(publish_status, remote_id, error)``."""
    try:
        if disable_notification:
            remote_id: Any = client.send_photo(
                photo_bytes,
                caption,
                disable_notification=True,
            )
        else:
            remote_id = client.send_photo(photo_bytes, caption)
    except TelegramUnknownOutcome as exc:
        return UNKNOWN_OUTCOME, None, str(exc) or exc.__class__.__name__
    except Exception as exc:  # noqa: BLE001 - definitive channel failure is reportable
        return "failed", None, f"{exc.__class__.__name__}: {_clip(str(exc), 200)}"
    if not isinstance(remote_id, str) or not remote_id.strip():
        return UNKNOWN_OUTCOME, None, "client returned no remote id"
    return "published", remote_id.strip(), None


def _publish_telegram_text(
    client: Any,
    text: str,
    *,
    disable_notification: bool = False,
) -> tuple[str, str | None, str | None]:
    """Attempt one Telegram text post; return ``(publish_status, remote_id, error)``."""
    try:
        if disable_notification:
            remote_id: Any = client.send_message(text, disable_notification=True)
        else:
            remote_id = client.send_message(text)
    except TelegramUnknownOutcome as exc:
        return UNKNOWN_OUTCOME, None, str(exc) or exc.__class__.__name__
    except Exception as exc:  # noqa: BLE001 - definitive channel failure is reportable
        return "failed", None, f"{exc.__class__.__name__}: {_clip(str(exc), 200)}"
    if not isinstance(remote_id, str) or not remote_id.strip():
        return UNKNOWN_OUTCOME, None, "client returned no remote id"
    return "published", remote_id.strip(), None


def _publish_to_channel(
    target: str,
    client: Any,
    materials: DigestMaterials,
    *,
    before_visible: Callable[[], bool] | None = None,
) -> tuple[str, str | None, str | None]:
    """Attempt one channel; return ``(publish_status, remote_id, error)``.

    ``publish_status`` is ``published``, ``unknown_outcome`` or ``failed``.  For
    Facebook, uploading unpublished photos happens before ``create_post``, so an
    error or timeout during upload cannot create a visible post and is treated
    as retryable ``failed``.  A missing remote id or transport loss during
    ``create_post`` is treated as ``unknown_outcome``.
    """
    if target == "telegram":
        if before_visible is not None and not before_visible():
            return "failed", None, "state_write: in_flight intent was not persisted"
        return _publish_telegram_photo(client, materials.image_png, materials.telegram_caption)
    fb_images = materials.facebook_images if materials.facebook_images else (materials.image_png,)
    photo_ids: list[str] = []
    try:
        for img in fb_images:
            uploaded_id = client.upload_unpublished_photo(img)
            if not isinstance(uploaded_id, str) or not uploaded_id.strip():
                return "failed", None, "upload returned no photo id"
            photo_ids.append(uploaded_id.strip())
    except Exception as exc:  # noqa: BLE001 - unpublished photo upload never creates a feed post
        return "failed", None, f"{exc.__class__.__name__}: {_clip(str(exc), 200)}"
    # Uploads are not visible posts: only now, immediately before create_post,
    # write the write-ahead intent.
    if before_visible is not None and not before_visible():
        return "failed", None, "state_write: in_flight intent was not persisted"
    try:
        remote_id: Any = client.create_post(materials.facebook_text, photo_ids)
    except FacebookUnknownOutcome as exc:
        return UNKNOWN_OUTCOME, None, str(exc) or exc.__class__.__name__
    except Exception as exc:  # noqa: BLE001 - definitive channel failure is reportable
        return "failed", None, f"{exc.__class__.__name__}: {_clip(str(exc), 200)}"
    if not isinstance(remote_id, str) or not remote_id.strip():
        return UNKNOWN_OUTCOME, None, "client returned no remote id"
    return "published", remote_id.strip(), None


def _record_alerts(state: dict[str, Any]) -> int:
    alerts = state.get("alerts_sent")
    return len(alerts) if isinstance(alerts, list) else 0


# --------------------------------------------------------------------------- #
# Main apply entry point
# --------------------------------------------------------------------------- #
def apply_digest(
    *,
    state: dict[str, Any],
    state_path: Path,
    kind: StatsKind,
    period: str,
    revision: int,
    source_sha256: str,
    materials: DigestMaterials | None,
    now_iso: str,
    run_id: str,
    dry_run: bool = False,
    replace: bool = False,
    telegram_client: TelegramTextClient | None = None,
    facebook_client: FacebookClient | None = None,
    alert_client: TelegramTextClient | None = None,
) -> ApplyOutcome:
    """Apply one quality-gated digest to the journal and the configured channels.

    ``state`` is mutated in place and persisted through
    :func:`publisher.digest_state.write_digest_state` after every channel
    outcome / journal change (never in dry-run).  The caller must pass
    ``materials`` whenever :func:`needs_materials` says so.
    """
    configured = configured_channels(telegram_client, facebook_client)
    clients: dict[str, Any] = {"telegram": telegram_client, "facebook": facebook_client}
    record = find_publication(state, kind, period)
    outcome = ApplyOutcome()

    def alert(key: str | None, category: str, detail: str) -> dict[str, Any]:
        text = alert_text(category, kind=kind, period=period, detail=detail, run_id=run_id)
        sent = dispatch_alert(
            state=state,
            alert_client=alert_client,
            key=key,
            category=category,
            text=text,
            dry_run=dry_run,
        )
        outcome.alerts.append(sent)
        return sent

    def commit() -> bool:
        if dry_run:
            return True
        try:
            write_digest_state(state_path, state)
        except (PublisherError, OSError) as exc:
            outcome.error = f"state_write: {exc}"
            outcome.item_state = "failed"
            outcome.reason = outcome.error
            return False
        outcome.state_changed = True
        return True

    def preflight() -> bool:
        """Prove the journal can be written before any channel is called.

        ``digest-state.json`` is the idempotency record: publishing a post and
        then failing to persist its remote id would risk a duplicate on the next
        run.  Writing the current (valid) journal before the first channel call
        turns an unwritable state directory into a clean failure with no posts.
        """
        if dry_run:
            return True
        try:
            write_digest_state(state_path, state)
        except (PublisherError, OSError) as exc:
            outcome.error = f"state_write: {exc}"
            outcome.item_state = "failed"
            outcome.reason = outcome.error
            return False
        return True

    def write_in_flight(channel: str, slot: str | None) -> bool:
        """Persist a write-ahead intent before the visible creation call."""
        if record is None:
            return False
        record["in_flight"] = {
            "channel": channel,
            "slot": slot,
            "started_at": now_iso,
            "run_id": run_id,
            "revision": revision,
            "source_sha256": source_sha256,
        }
        if not commit():
            record.pop("in_flight", None)
            return False
        return True

    # A dry run works on a detached record only; the journal on disk and
    # ``state`` are never mutated.
    if record is not None and dry_run:
        record = copy.deepcopy(record)

    # Recovery comes before any source/replace/pending/window decision. A
    # persisted intent is either cleared (target confirmed) or converted to
    # unknown_outcome with one alert and a single live write.
    reconciled = False
    recovery_checked = False
    if record is not None and isinstance(record.get("in_flight"), Mapping):
        recovery_checked = True
        recovery = recover_in_flight_intent(
            record,
            state,
            state_path,
            kind=kind,
            period=period,
            configured=configured,
            now_iso=now_iso,
            run_id=run_id,
            dry_run=dry_run,
            alert_client=alert_client,
        )
        outcome.alerts.extend(recovery.alerts)
        if recovery.error is not None:
            outcome.item_state = "failed"
            outcome.error = recovery.error
            outcome.reason = recovery.error
            outcome.channels = channel_view(record, configured=configured, dry_run=dry_run)
            return outcome
        if recovery.action == UNKNOWN_OUTCOME:
            outcome.item_state = UNKNOWN_OUTCOME
            outcome.reason = (
                f"unresolved in_flight intent for {recovery.alert_target}; "
                "marked unknown_outcome, manual review required; not resent"
            )
            outcome.channels = channel_view(record, configured=configured, dry_run=dry_run)
            outcome.would_publish = False
            outcome.state_changed = recovery.state_changed
            return outcome
        if recovery.state_changed:
            outcome.state_changed = True

    # A live run without any channel cannot publish anything: fail closed.
    if not dry_run and not configured:
        outcome.item_state = "failed"
        outcome.error = "no_channels"
        outcome.reason = "no publish channels configured (Telegram and Facebook are both off)"
        outcome.channels = channel_view(record, configured=(), dry_run=False)
        return outcome

    # Derive weekly Telegram series bookkeeping from the slots before any
    # source/replace/pending decision. Recovery above already normalized and
    # persisted its target; without an intent the correction is folded into the
    # next write (or the already-published branch below, once).
    if not recovery_checked:
        reconciled = reconcile_publication_state(
            record,
            state,
            kind,
            period,
            configured,
            dry_run=dry_run,
        )

    same_source = (
        record is not None
        and record.get("revision") == revision
        and record.get("source_sha256") == source_sha256
    )
    replacing = False

    # ------------------------------------------------------------------ #
    # 1. Existing publication, different source revision / SHA
    # ------------------------------------------------------------------ #
    if record is not None and not same_source:
        old_revision = record.get("revision")
        if has_any_post(record):
            if not replace:
                # Post-publication change: never touch the post, record + alert once.
                changes = record.get("post_publish_changes")
                if not isinstance(changes, list):
                    changes = []
                    if not dry_run:
                        record["post_publish_changes"] = changes
                existing_entry: dict[str, Any] | None = None
                for item in changes:
                    if (
                        isinstance(item, Mapping)
                        and item.get("revision") == revision
                        and item.get("source_sha256") == source_sha256
                    ):
                        existing_entry = item if isinstance(item, dict) else dict(item)
                        break
                appended = False
                if existing_entry is None:
                    existing_entry = {
                        "revision": revision,
                        "source_sha256": source_sha256,
                        "observed_at": now_iso,
                        "alerted": False,
                    }
                    if not dry_run:
                        changes.append(existing_entry)
                        appended = True
                key = post_change_alert_key(kind, period, revision, source_sha256)
                result = alert(
                    key,
                    "post_publish_change",
                    msg(
                        "stats_digest.alerts.post_publish_change",
                        old_revision=old_revision,
                        new_revision=revision,
                    ),
                )
                if not dry_run:
                    was_alerted = bool(existing_entry.get("alerted"))
                    if result["status"] in ("sent", "deduped"):
                        existing_entry["alerted"] = True
                    if (
                        appended or result["status"] == "sent" or not was_alerted or reconciled
                    ) and not commit():
                        outcome.channels = channel_view(record, configured=configured)
                        return outcome
                outcome.item_state = "post_publish_change"
                outcome.reason = (
                    f"source changed after publication: rev {old_revision} -> {revision}; "
                    "post left untouched (use --replace to republish as a new post)"
                )
                outcome.post_publish_change = (
                    existing_entry if not dry_run else dict(existing_entry)
                )
                outcome.would_publish = False
                outcome.channels = channel_view(record, configured=configured, dry_run=dry_run)
                return outcome

            # Explicit --replace: archive old ids, then publish the changed source as NEW posts.
            replacing = True
            if dry_run:
                outcome.item_state = "dry_run"
                outcome.would_publish = True
                outcome.reason = (
                    f"replace: source changed (rev {old_revision} -> {revision}); "
                    "would publish new posts and keep the old ids in previous_remote_ids"
                )
                outcome.channels = channel_view(None, configured=configured, dry_run=True)
                return outcome
            if materials is None:
                outcome.item_state = "failed"
                outcome.error = "materials_missing"
                outcome.reason = "materials were not built for --replace"
                outcome.channels = channel_view(record, configured=configured)
                return outcome
            previous = record.get("previous_remote_ids")
            if not isinstance(previous, list):
                previous = []
                record["previous_remote_ids"] = previous
            previous.append(
                {
                    "revision": old_revision if isinstance(old_revision, int) else 1,
                    "telegram": _archive_telegram_ids(record.get("telegram")),
                    "facebook": _remote_id(record.get("facebook")),
                }
            )
            record["revision"] = revision
            record["source_sha256"] = source_sha256
            record["telegram"] = None
            record["facebook"] = None
            record["post_publish_changes"] = []
            record["status"] = "partial"
            if not commit():
                outcome.channels = channel_view(record, configured=configured)
                return outcome
        else:
            # Nothing was ever posted: the fresh revision may simply be adopted.
            if dry_run:
                outcome.item_state = "dry_run"
                outcome.would_publish = True
                outcome.reason = (
                    f"source changed before first publication "
                    f"(rev {old_revision} -> {revision}); would publish the fresh revision"
                )
                outcome.channels = channel_view(None, configured=configured, dry_run=True)
                return outcome
            record["revision"] = revision
            record["source_sha256"] = source_sha256
            if not commit():
                outcome.channels = channel_view(record, configured=configured)
                return outcome

    # ------------------------------------------------------------------ #
    # 2. Fresh journal record
    # ------------------------------------------------------------------ #
    if record is None:
        if dry_run:
            outcome.item_state = "dry_run"
            outcome.would_publish = True
            outcome.reason = (
                f"would publish new {kind} digest for {period}"
                if configured
                else f"gate passed for {kind} {period}; no publish channels configured"
            )
            outcome.channels = channel_view(None, configured=configured, dry_run=True)
            return outcome
        record = ensure_publication(
            state,
            kind=kind,
            period=period,
            revision=revision,
            source_sha256=source_sha256,
            now_iso=now_iso,
        )

    # ------------------------------------------------------------------ #
    # 3. Decide which configured channels still need a post
    # ------------------------------------------------------------------ #
    pending = [channel for channel in configured if _is_channel_pending(record.get(channel))]
    view = channel_view(record, configured=configured, dry_run=dry_run)

    if dry_run:
        outcome.channels = view
        if pending:
            outcome.item_state = "dry_run"
            outcome.would_publish = True
            outcome.reason = "would publish missing channel(s): " + ", ".join(pending)
            return outcome
        unknown = [channel for channel in CHANNELS if _is_unknown(record.get(channel))]
        if unknown:
            outcome.item_state = UNKNOWN_OUTCOME
            outcome.reason = f"channel outcome unknown: {', '.join(unknown)}; would not resend"
            for channel in unknown:
                for target_name in _unknown_alert_targets(channel, record.get(channel)):
                    alert(
                        unknown_outcome_alert_key(
                            kind, period, target_name, revision, source_sha256
                        ),
                        "unknown_outcome",
                        msg("stats_digest.alerts.unknown_outcome", channel=target_name),
                    )
            return outcome
        outcome.item_state = "already_published"
        outcome.reason = "already published; source revision/SHA unchanged"
        return outcome

    if not pending:
        unknown = [channel for channel in CHANNELS if _is_unknown(record.get(channel))]
        outcome.channels = view
        if unknown:
            outcome.item_state = UNKNOWN_OUTCOME
            outcome.reason = (
                f"channel outcome unknown: {', '.join(unknown)}; not resent, needs manual review"
            )
            before = _record_alerts(state)
            for channel in unknown:
                for target_name in _unknown_alert_targets(channel, record.get(channel)):
                    alert(
                        unknown_outcome_alert_key(
                            kind, period, target_name, revision, source_sha256
                        ),
                        "unknown_outcome",
                        msg("stats_digest.alerts.unknown_outcome", channel=target_name),
                    )
            if (_record_alerts(state) != before or reconciled) and not commit():
                outcome.channels = view
                return outcome
            return outcome
        if reconciled and not commit():
            outcome.channels = view
            return outcome
        outcome.item_state = "already_published"
        outcome.reason = "already published; source revision/SHA unchanged"
        return outcome

    # ------------------------------------------------------------------ #
    # 4. Real publication of the pending channels (one by one, state after each)
    # ------------------------------------------------------------------ #
    if materials is None:
        outcome.item_state = "failed"
        outcome.error = "materials_missing"
        outcome.reason = "materials were not built for publishing"
        outcome.channels = view
        return outcome

    # Fail closed before the first channel call when the journal is unwritable.
    if not preflight():
        outcome.channels = view
        return outcome

    handled_unknown: set[str] = set()
    for channel in pending:
        if channel == "telegram" and materials.telegram_series:
            tg_entry = record.get("telegram")
            if not _is_series(tg_entry):
                tg_entry = {
                    "status": "partial",
                    "remote_id": None,
                    "published_at": None,
                    "unknown_at": None,
                    "posts": {slot: None for slot in TELEGRAM_SERIES_SLOTS},
                }
                record["telegram"] = tg_entry
            assert isinstance(tg_entry, dict)
            posts = tg_entry["posts"]
            assert isinstance(posts, dict)
            for post in materials.telegram_series:
                if post.followup_text is not None:
                    posts.setdefault(f"{post.slot}_followup", None)
            series_error: str | None = None
            series_failed = False

            def _commit_series_step(
                step_slot: str,
                step_status: str,
                step_rid: str | None,
                step_err: str | None,
                step_snapshot: dict[str, Any],
                *,
                entry_ref: dict[str, Any] = tg_entry,
                posts_ref: dict[str, Any] = posts,
                channel_name: str = channel,
            ) -> bool:
                """Persist one Telegram series slot outcome; return True to continue."""
                nonlocal series_error, series_failed

                def restore_and_fail() -> bool:
                    record.clear()
                    record.update(step_snapshot)
                    restored_view = channel_view(record, configured=configured, dry_run=False).get(
                        channel_name, {}
                    )
                    view[channel_name] = {
                        **restored_view,
                        "state": "failed",
                        "error": outcome.error,
                    }
                    outcome.channels = view
                    return False

                if step_status == "published":
                    assert step_rid is not None
                    posts_ref[step_slot] = {"remote_id": step_rid, "published_at": now_iso}
                    if entry_ref.get("remote_id") is None:
                        entry_ref["remote_id"] = step_rid
                    if record.get("first_published_at") is None:
                        record["first_published_at"] = now_iso
                    outcome.published_any = True
                elif step_status == UNKNOWN_OUTCOME:
                    posts_ref[step_slot] = {
                        "remote_id": None,
                        "status": UNKNOWN_OUTCOME,
                        "unknown_at": now_iso,
                    }
                    entry_ref["unknown_at"] = now_iso
                    handled_unknown.add(channel_name)
                    alert(
                        unknown_outcome_alert_key(
                            kind, period, f"telegram:{step_slot}", revision, source_sha256
                        ),
                        "unknown_outcome",
                        msg("stats_digest.alerts.unknown_outcome", channel=f"telegram:{step_slot}"),
                    )
                    entry_ref["status"] = _series_summary_status(posts_ref)
                    record["status"] = _record_status(record, configured)
                    record.pop("in_flight", None)
                    if not commit():
                        return restore_and_fail()
                    return False
                else:
                    series_failed = True
                    series_error = step_err
                    alert(
                        channel_failure_alert_key(
                            kind,
                            period,
                            f"telegram:{step_slot}",
                            revision,
                            source_sha256,
                            step_err or "unknown error",
                        ),
                        "channel_failed",
                        msg(
                            "stats_digest.alerts.channel_failed",
                            channel=f"telegram:{step_slot}",
                            error=step_err or msg("stats_digest.alerts.unknown_error"),
                        ),
                    )
                    entry_ref["status"] = _series_summary_status(posts_ref)
                    record["status"] = _record_status(record, configured)
                    record.pop("in_flight", None)
                    if not commit():
                        return restore_and_fail()
                    return False
                entry_ref["status"] = _series_summary_status(posts_ref)
                if entry_ref["status"] == "published":
                    entry_ref["published_at"] = now_iso
                record["status"] = _record_status(record, configured)
                if record["status"] == "published":
                    _advance_last(state, kind, period)
                record.pop("in_flight", None)
                if not commit():
                    return restore_and_fail()
                return True

            for post in materials.telegram_series:
                existing_slot = posts.get(post.slot)
                if _is_unknown(existing_slot):
                    break
                if _remote_id(existing_slot) is None:
                    if not write_in_flight(channel, post.slot):
                        view[channel] = {
                            **channel_view(record, configured=configured, dry_run=False).get(
                                channel, {}
                            ),
                            "state": "failed",
                            "error": outcome.error,
                        }
                        outcome.channels = view
                        return outcome
                    step_snapshot = copy.deepcopy(record)
                    publish_status, remote_id, error = _publish_telegram_photo(
                        clients[channel],
                        post.image_png,
                        post.caption,
                        disable_notification=post.disable_notification,
                    )
                    if not _commit_series_step(
                        post.slot, publish_status, remote_id, error, step_snapshot
                    ):
                        if outcome.error is not None:
                            return outcome
                        break
                if post.followup_text is not None:
                    followup_slot = f"{post.slot}_followup"
                    existing_followup = posts.get(followup_slot)
                    if _is_unknown(existing_followup):
                        break
                    if _remote_id(existing_followup) is None:
                        if not write_in_flight(channel, followup_slot):
                            view[channel] = {
                                **channel_view(record, configured=configured, dry_run=False).get(
                                    channel, {}
                                ),
                                "state": "failed",
                                "error": outcome.error,
                            }
                            outcome.channels = view
                            return outcome
                        step_snapshot = copy.deepcopy(record)
                        f_status, f_rid, f_error = _publish_telegram_text(
                            clients[channel],
                            post.followup_text,
                            disable_notification=True,
                        )
                        if not _commit_series_step(
                            followup_slot, f_status, f_rid, f_error, step_snapshot
                        ):
                            if outcome.error is not None:
                                return outcome
                            break
            series_status = _series_summary_status(posts)
            tg_entry["status"] = series_status
            if series_status == "published":
                if tg_entry.get("published_at") is None:
                    tg_entry["published_at"] = now_iso
                view_state = "published"
            elif series_status == UNKNOWN_OUTCOME:
                view_state = UNKNOWN_OUTCOME
            elif series_failed:
                view_state = "failed"
            else:
                view_state = "partial"
            posts_view = _series_posts_view(posts, is_configured=True, dry_run=False)
            for post_slot, pv in posts_view.items():
                if (
                    pv["state"] == "already_published"
                    and posts.get(post_slot) is not None
                    and pv["published_at"] == now_iso
                ):
                    pv["state"] = "published"
            view[channel] = {
                "state": view_state,
                "remote_id": tg_entry.get("remote_id"),
                "published_at": tg_entry.get("published_at"),
                "posts": posts_view,
            }
            if series_error is not None:
                view[channel]["error"] = series_error
            if tg_entry.get("unknown_at") is not None:
                view[channel]["unknown_at"] = tg_entry.get("unknown_at")
            continue

        single_intent_snapshot: dict[str, Any] | None = None

        def before_single_visible(channel_name: str = channel) -> bool:
            nonlocal single_intent_snapshot
            if not write_in_flight(channel_name, None):
                return False
            single_intent_snapshot = copy.deepcopy(record)
            return True

        publish_status, remote_id, error = _publish_to_channel(
            channel,
            clients[channel],
            materials,
            before_visible=before_single_visible,
        )
        if outcome.error is not None and single_intent_snapshot is None:
            # Intent write failed before any visible post: no channel_failed
            # alert, no channel result; the next run may retry the channel.
            view[channel] = {
                **channel_view(record, configured=configured, dry_run=False).get(channel, {}),
                "state": "failed",
                "error": outcome.error,
            }
            outcome.channels = view
            return outcome
        if publish_status == "published":
            assert remote_id is not None
            record[channel] = {"remote_id": remote_id, "published_at": now_iso}
            if record.get("first_published_at") is None:
                record["first_published_at"] = now_iso
            view[channel] = {
                "state": "published",
                "remote_id": remote_id,
                "published_at": now_iso,
            }
            outcome.published_any = True
        elif publish_status == UNKNOWN_OUTCOME:
            record[channel] = {
                "remote_id": None,
                "status": UNKNOWN_OUTCOME,
                "unknown_at": now_iso,
            }
            view[channel] = {
                "state": UNKNOWN_OUTCOME,
                "remote_id": None,
                "unknown_at": now_iso,
            }
            handled_unknown.add(channel)
            alert(
                unknown_outcome_alert_key(kind, period, channel, revision, source_sha256),
                "unknown_outcome",
                msg("stats_digest.alerts.unknown_outcome", channel=channel),
            )
        else:
            view[channel] = {"state": "failed", "remote_id": None, "error": error}
            alert(
                channel_failure_alert_key(
                    kind, period, channel, revision, source_sha256, error or "unknown error"
                ),
                "channel_failed",
                msg(
                    "stats_digest.alerts.channel_failed",
                    channel=channel,
                    error=error or msg("stats_digest.alerts.unknown_error"),
                ),
            )
        record.pop("in_flight", None)
        record["status"] = _record_status(record, configured)
        if record["status"] == "published":
            _advance_last(state, kind, period)
        if not commit():
            if single_intent_snapshot is not None:
                record.clear()
                record.update(single_intent_snapshot)
            view[channel] = {
                **channel_view(record, configured=configured, dry_run=False).get(channel, {}),
                "state": "failed",
                "error": outcome.error,
            }
            outcome.channels = view
            return outcome

    # Pre-existing unknown channels (from an earlier run): retry only the alert if
    # it was never delivered; never resend the post.
    for channel in CHANNELS:
        if channel in handled_unknown or not _is_unknown(record.get(channel)):
            continue
        before = _record_alerts(state)
        for target_name in _unknown_alert_targets(channel, record.get(channel)):
            alert(
                unknown_outcome_alert_key(kind, period, target_name, revision, source_sha256),
                "unknown_outcome",
                msg("stats_digest.alerts.unknown_outcome", channel=target_name),
            )
        if _record_alerts(state) != before and not commit():
            outcome.channels = view
            return outcome

    outcome.channels = view
    unknown = [channel for channel in CHANNELS if _is_unknown(record.get(channel))]
    if unknown:
        outcome.item_state = UNKNOWN_OUTCOME
        outcome.reason = (
            f"channel outcome unknown: {', '.join(unknown)}; not resent, needs manual review"
        )
    elif record.get("status") == "published":
        outcome.item_state = "replaced" if replacing else "published"
        outcome.reason = (
            "republished changed source as new posts"
            if replacing
            else "published to all configured channels"
        )
    else:
        missing = [channel for channel in configured if _is_channel_pending(record.get(channel))]
        outcome.item_state = "partial"
        outcome.reason = "channel(s) not published: " + ", ".join(missing or configured)
    return outcome
