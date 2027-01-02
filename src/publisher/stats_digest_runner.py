"""Orchestrator for the statistical digest publish pipeline (plan stages 2.2-2.5, 5.3-5.4).

Traceability: REQ-STATS-003, REQ-STATS-004, REQ-STATS-005, INV-STATS-002, INV-STATS-003.

``run_stats_digest`` is the single entry point behind ``publisher stats-digest``:
it resolves the expected/requested period, enforces the Europe/Kyiv publish
window (with catch-up), fetches and gates the parser statistics, drives the
monthly "waiting for a complete month" lifecycle, renders texts/PNG, delegates
publication to :mod:`publisher.stats_digest_apply`, and returns a structured
report plus the process exit code.

Semantics at a glance
---------------------

* Accepted ``kind`` values: ``auto``, ``weekly``, ``monthly``.  ``auto`` without
  ``--period`` evaluates the expected previous ISO week and/or the expected
  previous calendar month.  An explicit ``--period`` infers the kind for
  ``auto`` and is always window-gated unless ``--force``/``--dry-run``.
* Publish windows (Europe/Kyiv, inclusive): weekly Mon 08:30 - Wed 08:30;
  monthly day 1 09:30 - day 3 09:30.  ``--force`` and ``--dry-run`` bypass the
  window; they never bypass the quality gate.
* Weekly ``auto``: outside the window the expected week is still fetched only
  if a post already exists for it (post-publication change detection / partial
  channel catch-up); otherwise the item is ``skipped_outside_window``.
* Monthly ``auto``: from day 1 09:30 onward the expected month is evaluated
  every day.  Missing/partial source before the completion deadline
  (first day of the next month + ``monthly_grace_days``) yields
  ``waiting_for_complete_month`` with no alert and no state write (daily retry);
  on/after the deadline the item is ``blocked`` with one deduped alert.  A
  complete month may still be published after the window (catch-up) when the
  gate passes.
* Bootstrap cutoff (``monthly_start_period``, default ``2026-12``): in automatic
  mode an expected month earlier than the cutoff is reported as
  ``skipped_before_bootstrap`` and is never fetched, alerted or written.  The
  cutoff is ignored for explicit ``--period``/``--kind monthly`` runs and can
  be disabled by passing an empty value/``None``.  This keeps legacy pre-launch
  months (for example missing 2026-11) from turning weekly ``auto`` runs red.
* Exit code 0 for result ``ok``/``waiting_for_complete_month``/``skipped``/
  ``dry_run``; 1 for ``blocked``/``failed`` (integrity/gate errors, monthly
  deadline miss, channel failures, unknown outcomes, corrupt/unwritable state).
* Dry-run sends no posts, no alerts and writes no state; ``--report-out`` /
  ``--image-out`` files are the only writes it performs.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from publisher.digest_state import (
    DIGEST_STATE_FILENAME,
    find_publication,
    load_digest_state,
    write_digest_state,
)
from publisher.errors import PublisherError, StateCorrupt
from publisher.facebook_client import FacebookClient
from publisher.graphics.stats_digest import (
    THEME_DARK_TG,
    render_monthly_series_pngs,
    render_weekly_series_pngs,
)
from publisher.graphics.stats_digest_facebook import (
    render_facebook_monthly_carousel_pngs,
    render_facebook_weekly_carousel_pngs,
)
from publisher.messages import msg
from publisher.stats_digest import (
    evaluate_quality_gate,
    expected_monthly_period,
    expected_weekly_period,
    period_bounds,
)
from publisher.stats_digest_apply import (
    UNKNOWN_OUTCOME,
    DigestMaterials,
    TelegramPostMaterial,
    alert_text,
    apply_digest,
    channel_view,
    configured_channels,
    dispatch_alert,
    gate_alert_key,
    has_any_post,
    in_flight_target_confirmed,
    materials_alert_key,
    monthly_overdue_alert_key,
    needs_materials,
    recover_in_flight_intent,
)
from publisher.stats_digest_materials import (
    build_digest_title,
    build_facebook_monthly_text,
    build_facebook_weekly_text,
    build_monthly_telegram_posts,
    build_weekly_telegram_posts,
)
from publisher.stats_source import StatsDatasetResult, StatsKind, StatsSource
from publisher.telegram_client import TelegramTextClient
from publisher.timectx import KYIV, RunContext, iso

REPORT_SCHEMA_VERSION = 1
REPORT_FILENAME = "stats-digest-report.json"
DEFAULT_MONTHLY_GRACE_DAYS = 7
DEFAULT_MONTHLY_START_PERIOD = "2026-12"
DIGEST_KINDS: tuple[str, ...] = ("auto", "weekly", "monthly")
#: Result strings that map to process exit code 0 (``ok`` covers published,
#: replaced, already-published, post-publication observation and skipped mixes).
OK_RESULTS = frozenset({"ok", "waiting_for_complete_month", "skipped", "dry_run"})

WEEKLY_WINDOW_START = time(8, 30)
WEEKLY_WINDOW_END = time(8, 30)
MONTHLY_WINDOW_START = time(9, 30)
MONTHLY_WINDOW_END = time(9, 30)

_WEEK_PERIOD_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_MONTH_PERIOD_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


@dataclass
class DigestRunResult:
    """Result of one stats-digest run: the JSON-able report and the exit code."""

    report: dict[str, Any]
    exit_code: int


# --------------------------------------------------------------------------- #
# Time helpers (Europe/Kyiv)
# --------------------------------------------------------------------------- #
def normalize_now(now: datetime) -> datetime:
    """Return ``now`` in Europe/Kyiv; a naive value is assumed to be Kyiv wall time."""
    if now.tzinfo is None:
        return now.replace(tzinfo=KYIV)
    return now.astimezone(KYIV)


def normalize_monthly_start_period(value: str | None) -> str | None:
    """Normalize the automatic-monthly bootstrap cutoff (``YYYY-MM`` or ``None``)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if _MONTH_PERIOD_RE.fullmatch(text) is None:
        raise ValueError(
            f"invalid monthly start period {value!r}: expected YYYY-MM or an empty value"
        )
    return text


def publish_window(kind: StatsKind, period: str) -> tuple[datetime, datetime]:
    """Inclusive publish/catch-up window for a specific period (Europe/Kyiv).

    Weekly: the Monday after the ISO week at 08:30 through Wednesday 08:30.
    Monthly: day 1 of the next month at 09:30 through day 3 09:30.
    """
    _, period_end = period_bounds(kind, period)
    first_day = period_end + timedelta(days=1)
    start_time = WEEKLY_WINDOW_START if kind == "weekly" else MONTHLY_WINDOW_START
    end_time = WEEKLY_WINDOW_END if kind == "weekly" else MONTHLY_WINDOW_END
    start = datetime.combine(first_day, start_time, tzinfo=KYIV)
    end = datetime.combine(first_day + timedelta(days=2), end_time, tzinfo=KYIV)
    return start, end


def monthly_completion_deadline(period: str, grace_days: int = DEFAULT_MONTHLY_GRACE_DAYS) -> date:
    """Deadline date for a monthly digest: next month start + ``grace_days``.

    The month is considered overdue from 00:00 Europe/Kyiv on that date.
    """
    _, period_end = period_bounds("monthly", period)
    next_month_start = period_end + timedelta(days=1)
    return next_month_start + timedelta(days=max(0, int(grace_days)))


def window_info(
    kind: StatsKind,
    period: str,
    now_kyiv: datetime,
    *,
    grace_days: int = DEFAULT_MONTHLY_GRACE_DAYS,
) -> dict[str, Any]:
    """Serializable window block for a report item."""
    start, end = publish_window(kind, period)
    info: dict[str, Any] = {"start": iso(start), "end": iso(end), "open": start <= now_kyiv <= end}
    if kind == "monthly":
        info["deadline"] = monthly_completion_deadline(period, grace_days).isoformat()
    return info


# --------------------------------------------------------------------------- #
# Period selection
# --------------------------------------------------------------------------- #
def _is_valid_weekly_period(period: str) -> bool:
    if _WEEK_PERIOD_RE.fullmatch(period) is None:
        return False
    try:
        period_bounds("weekly", period)
    except ValueError:
        return False
    return True


def _is_valid_monthly_period(period: str) -> bool:
    return _MONTH_PERIOD_RE.fullmatch(period) is not None


def infer_kind_from_period(period: str) -> StatsKind | None:
    """Infer ``weekly``/``monthly`` from an explicit period id, or ``None``."""
    if _is_valid_weekly_period(period):
        return "weekly"
    if _is_valid_monthly_period(period):
        return "monthly"
    return None


def resolve_targets(
    kind: str, period: str | None, on_date: date
) -> tuple[list[tuple[StatsKind, str]], bool]:
    """Resolve the ``(kind, period)`` targets for a run.

    Returns ``(targets, automatic)`` where ``automatic`` is True when periods
    were derived from the run date (as opposed to an explicit ``--period``).
    Raises :class:`ValueError` for an invalid kind/period combination.
    """
    if kind not in DIGEST_KINDS:
        raise ValueError(f"unsupported kind {kind!r}; expected one of {', '.join(DIGEST_KINDS)}")
    if period is not None:
        requested = period.strip()
        if kind == "auto":
            inferred = infer_kind_from_period(requested)
            if inferred is None:
                raise ValueError(
                    f"invalid period {period!r}: expected an ISO week YYYY-WNN or month YYYY-MM"
                )
            return [(inferred, requested)], False
        if kind == "weekly":
            if not _is_valid_weekly_period(requested):
                raise ValueError(
                    f"invalid weekly period {period!r}: expected an existing ISO week YYYY-WNN"
                )
            return [("weekly", requested)], False
        if not _is_valid_monthly_period(requested):
            raise ValueError(f"invalid monthly period {period!r}: expected YYYY-MM")
        return [("monthly", requested)], False

    targets: list[tuple[StatsKind, str]] = []
    if kind in ("auto", "weekly"):
        targets.append(("weekly", expected_weekly_period(on_date)))
    if kind in ("auto", "monthly"):
        targets.append(("monthly", expected_monthly_period(on_date)))
    return targets, True


# --------------------------------------------------------------------------- #
# Source helpers
# --------------------------------------------------------------------------- #
def monthly_completeness(dataset: StatsDatasetResult) -> tuple[str, str | None]:
    """Classify a monthly dataset as ``complete``/``partial``/``missing``/``error``.

    ``missing`` and ``partial`` drive the waiting-for-complete-month lifecycle.
    Everything else (manifest/schema/SHA/path/status mismatch, unexpected
    payload) is an integrity error and alerts immediately.
    """
    if dataset.error is not None:
        if dataset.error == "missing_in_manifest" or dataset.error.startswith("fetch:"):
            return "missing", dataset.error
        return "error", dataset.error
    payload = dataset.payload
    if not isinstance(payload, dict):
        return "error", "payload missing"
    status = payload.get("status")
    period_obj = payload.get("period")
    covered = period_obj.get("covered_days") if isinstance(period_obj, dict) else None
    expected = period_obj.get("expected_days") if isinstance(period_obj, dict) else None
    missing_days = period_obj.get("missing_days") if isinstance(period_obj, dict) else None
    if status != "ok":
        return "partial", f"status={status!r}"
    if (
        isinstance(covered, int)
        and not isinstance(covered, bool)
        and isinstance(expected, int)
        and not isinstance(expected, bool)
        and covered < expected
    ):
        return "partial", f"covered_days {covered}/{expected}"
    if isinstance(missing_days, list) and missing_days:
        return "partial", f"missing_days={len(missing_days)}"
    return "complete", None


def _source_revision(payload: dict[str, Any] | None) -> int | None:
    if payload is None:
        return None
    raw = payload.get("revision")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    return None


# --------------------------------------------------------------------------- #
# Materials / files
# --------------------------------------------------------------------------- #
def _build_materials(kind: StatsKind, period: str, payload: dict[str, Any]) -> DigestMaterials:
    if kind == "weekly":
        tg_posts = build_weekly_telegram_posts(period, payload)
        tg_pngs = dict(render_weekly_series_pngs(period, payload, theme=THEME_DARK_TG))
        facebook_text = build_facebook_weekly_text(period, payload)
        fb_pngs = render_facebook_weekly_carousel_pngs(period, payload)
    else:
        tg_posts = build_monthly_telegram_posts(period, payload)
        tg_pngs = dict(render_monthly_series_pngs(period, payload, theme=THEME_DARK_TG))
        facebook_text = build_facebook_monthly_text(period, payload)
        fb_pngs = render_facebook_monthly_carousel_pngs(period, payload)
    telegram_series = tuple(
        TelegramPostMaterial(
            slot=post.slot,
            image_png=tg_pngs[post.slot],
            caption=post.caption,
            disable_notification=(index > 0),
            followup_text=post.followup_text,
        )
        for index, post in enumerate(tg_posts)
    )
    facebook_images = tuple(png for _slot, png in fb_pngs)
    return DigestMaterials(
        title=build_digest_title(kind, period),
        telegram_caption=tg_posts[0].caption,
        facebook_text=facebook_text,
        image_png=tg_pngs[tg_posts[0].slot],
        telegram_series=telegram_series,
        facebook_images=facebook_images,
    )


def image_target(image_out: Path, kind: StatsKind, period: str, *, multiple: bool) -> Path:
    """Resolve ``--image-out`` to one PNG path.

    A path ending in ``.png`` is a file (when several items are rendered for one
    run, ``-<kind>-<period>`` is inserted before the suffix); any other path is
    treated as a directory receiving ``<kind>-<period>.png``.
    """
    target = Path(image_out)
    if target.suffix.lower() == ".png" and not target.is_dir():
        if multiple:
            return target.with_name(f"{target.stem}-{kind}-{period}.png")
        return target
    return target / f"{kind}-{period}.png"


def series_image_targets(
    image_out: Path,
    kind: StatsKind,
    period: str,
    slots: tuple[str, ...],
    *,
    multiple: bool,
) -> list[Path]:
    """Resolve ``--image-out`` to N PNG paths for a multi-post weekly series."""
    target = Path(image_out)
    if target.suffix.lower() == ".png" and not target.is_dir():
        stem = f"{target.stem}-{kind}-{period}" if multiple else target.stem
        return [
            target.with_name(f"{stem}-{index}-{slot}.png")
            for index, slot in enumerate(slots, start=1)
        ]
    return [
        target / f"{kind}-{period}-{index}-{slot}.png" for index, slot in enumerate(slots, start=1)
    ]


def _write_image(target: Path, data: bytes) -> str | None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    except OSError as exc:
        return f"image_write: {exc}"
    return None


def _persist_state(state: dict[str, Any], state_path: Path) -> str | None:
    """Write the journal; return an error string instead of raising."""
    try:
        write_digest_state(state_path, state)
    except (PublisherError, OSError) as exc:
        return f"state_write: {exc}"
    return None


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


# --------------------------------------------------------------------------- #
# Report item helpers
# --------------------------------------------------------------------------- #
def _clip(text: str, limit: int = 500) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


def _item(
    *,
    kind: str,
    period: str,
    item_state: str,
    reason: str | None = None,
    gate: dict[str, Any] | None = None,
    source_sha256: str | None = None,
    revision: int | None = None,
    channels: dict[str, dict[str, Any]] | None = None,
    alerts: list[dict[str, Any]] | None = None,
    would_publish: bool = False,
    post_publish_change: dict[str, Any] | None = None,
    window: dict[str, Any] | None = None,
    state_changed: bool = False,
    image_out: str | None = None,
    image_outs: list[str] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "period": period,
        "state": item_state,
        "reason": reason,
        "gate": gate,
        "source_sha256": source_sha256,
        "revision": revision,
        "channels": channels if channels is not None else {},
        "alerts": alerts if alerts is not None else [],
        "would_publish": would_publish,
        "post_publish_change": post_publish_change,
        "window": window,
        "state_changed": state_changed,
        "image_out": image_out,
        "image_outs": image_outs if image_outs is not None else [],
        "error": error,
    }


def _aggregate_result(items: list[dict[str, Any]], *, dry_run: bool) -> str:
    states = [str(item.get("state", "failed")) for item in items]
    if any(state in ("failed", "partial", UNKNOWN_OUTCOME, "unknown_outcome") for state in states):
        return "failed"
    if "blocked" in states:
        return "blocked"
    if dry_run:
        return "dry_run"
    if any(state in ("published", "replaced") for state in states):
        return "ok"
    if "waiting_for_complete_month" in states:
        return "waiting_for_complete_month"
    if any(state in ("already_published", "post_publish_change") for state in states):
        return "ok"
    return "skipped"


def _emit_alert(
    *,
    state: dict[str, Any],
    state_path: Path,
    alert_client: TelegramTextClient | None,
    key: str,
    category: str,
    kind: str,
    period: str,
    detail: str,
    run_id: str,
    dry_run: bool,
) -> tuple[dict[str, Any], str | None]:
    """Send/dedup one runner-level alert and persist the dedup key.

    Returns ``(report_entry, state_write_error)``.
    """
    text = alert_text(category, kind=kind, period=period, detail=detail, run_id=run_id)
    result = dispatch_alert(
        state=state,
        alert_client=alert_client,
        key=key,
        category=category,
        text=text,
        dry_run=dry_run,
    )
    write_error: str | None = None
    if not dry_run and result["status"] == "sent":
        write_error = _persist_state(state, state_path)
    return result, write_error


# --------------------------------------------------------------------------- #
# One target (kind + period)
# --------------------------------------------------------------------------- #
def _run_item(
    *,
    kind: StatsKind,
    period: str,
    automatic: bool,
    state: dict[str, Any],
    state_path: Path,
    now_kyiv: datetime,
    now_iso: str,
    run_id: str,
    source: StatsSource,
    dry_run: bool,
    force: bool,
    replace: bool,
    telegram_client: TelegramTextClient | None,
    facebook_client: FacebookClient | None,
    alert_client: TelegramTextClient | None,
    image_out: Path | None,
    multiple_targets: bool,
    monthly_grace_days: int,
    monthly_start_period: str | None,
) -> dict[str, Any]:
    """Evaluate, gate and (unless dry-run) publish one digest period."""
    configured = configured_channels(telegram_client, facebook_client)
    record = find_publication(state, kind, period)
    window = window_info(kind, period, now_kyiv, grace_days=monthly_grace_days)
    window_start, _window_end = publish_window(kind, period)
    deadline = (
        monthly_completion_deadline(period, monthly_grace_days) if kind == "monthly" else None
    )

    # ---- unresolved write-ahead intent on startup ----------------------- #
    # This must run before bootstrap/window/fetch decisions: an interrupted
    # visible creation must surface as unknown_outcome even if the current
    # source is missing or the period is outside its window. Confirmed targets
    # are left to apply_digest(), which clears the intent and continues.
    if (
        record is not None
        and isinstance(record.get("in_flight"), dict)
        and not in_flight_target_confirmed(record)
    ):
        recovery_target = copy.deepcopy(record) if dry_run else record
        recovery = recover_in_flight_intent(
            recovery_target,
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
        recovery_channels = channel_view(recovery_target, configured=configured, dry_run=dry_run)
        if recovery.error is not None:
            return _item(
                kind=kind,
                period=period,
                item_state="failed",
                reason=recovery.error,
                error=recovery.error,
                channels=recovery_channels,
                alerts=recovery.alerts,
                revision=recovery.revision,
                source_sha256=recovery.source_sha256,
                window=window,
                state_changed=recovery.state_changed,
            )
        if recovery.action == UNKNOWN_OUTCOME:
            return _item(
                kind=kind,
                period=period,
                item_state=UNKNOWN_OUTCOME,
                reason=(
                    f"unresolved in_flight intent for {recovery.alert_target}; "
                    "marked unknown_outcome, manual review required; not resent"
                ),
                channels=recovery_channels,
                alerts=recovery.alerts,
                revision=recovery.revision,
                source_sha256=recovery.source_sha256,
                window=window,
                state_changed=recovery.state_changed,
            )

    def record_view() -> dict[str, dict[str, Any]]:
        return channel_view(record, configured=configured, dry_run=dry_run)

    # ---- auto monthly bootstrap cutoff --------------------------------- #
    if (
        kind == "monthly"
        and automatic
        and record is None
        and monthly_start_period is not None
        and period < monthly_start_period
    ):
        return _item(
            kind=kind,
            period=period,
            item_state="skipped_before_bootstrap",
            reason=(
                f"monthly {period} predates auto bootstrap cutoff {monthly_start_period}; "
                "skipped without fetch or alert"
            ),
            channels=record_view(),
            window=window,
        )

    # ---- window / catch-up decision ------------------------------------ #
    evaluate = True
    skip_reason: str | None = None
    if not (force or dry_run):
        if automatic:
            if kind == "weekly":
                evaluate = bool(window["open"]) or has_any_post(record)
                skip_reason = (
                    "outside weekly publish window (Mon 08:30 - Wed 08:30 Europe/Kyiv); "
                    "catch-up does not apply"
                )
            else:
                # Auto monthly is retried daily from day 1 09:30 until resolved:
                # waiting before the deadline, overdue alert after it.
                evaluate = has_any_post(record) or now_kyiv >= window_start
                skip_reason = "before monthly publish window (day 1 09:30 Europe/Kyiv)"
        else:
            evaluate = bool(window["open"])
            skip_reason = (
                "outside weekly publish window (Mon 08:30 - Wed 08:30 Europe/Kyiv); "
                "use --force or --dry-run for a manual period"
                if kind == "weekly"
                else "outside monthly publish window (day 1 09:30 - day 3 09:30 Europe/Kyiv); "
                "use --force or --dry-run for a manual period"
            )
    if not evaluate:
        return _item(
            kind=kind,
            period=period,
            item_state="skipped_outside_window",
            reason=skip_reason,
            channels=record_view(),
            window=window,
        )

    # ---- fetch + gate -------------------------------------------------- #
    try:
        dataset = source.fetch(kind, period)
    except Exception as exc:  # noqa: BLE001 - every source problem must fail closed
        dataset = StatsDatasetResult(
            kind=kind,
            period=period,
            error=f"source: {exc.__class__.__name__}: {exc}",
        )
    payload = dataset.payload if isinstance(dataset.payload, dict) else None
    # Only a verified source exposes a canonical SHA: a payload that failed
    # integrity checks (e.g. sha_mismatch) must not feed a dedup key or report.
    source_sha256 = (
        dataset.sha256 if dataset.error is None and isinstance(dataset.sha256, str) else None
    )
    revision = _source_revision(payload)
    decision = evaluate_quality_gate(dataset, on_date=now_kyiv.date(), expected_period_id=period)
    gate = decision.as_dict()

    # ---- monthly waiting / completion deadline -------------------------- #
    if kind == "monthly":
        completeness, detail = monthly_completeness(dataset)
        if completeness in ("missing", "partial"):
            assert deadline is not None
            gap = f" ({detail})" if detail else ""
            if now_kyiv.date() >= deadline:
                reason = (
                    f"monthly {period} is still {completeness} on/after completion deadline "
                    f"{deadline.isoformat()}{gap}"
                )
                alert_result, write_error = _emit_alert(
                    state=state,
                    state_path=state_path,
                    alert_client=alert_client,
                    key=monthly_overdue_alert_key(period),
                    category="monthly_overdue",
                    kind=kind,
                    period=period,
                    detail=msg(
                        "stats_digest.alerts.monthly_overdue",
                        period=period,
                        condition=msg(
                            "stats_digest.alerts.monthly_condition_missing"
                            if completeness == "missing"
                            else "stats_digest.alerts.monthly_condition_partial"
                        ),
                        deadline=deadline.isoformat(),
                        gap=gap,
                    ),
                    run_id=run_id,
                    dry_run=dry_run,
                )
                if write_error is not None:
                    return _item(
                        kind=kind,
                        period=period,
                        item_state="failed",
                        reason=write_error,
                        error=write_error,
                        gate=gate,
                        source_sha256=source_sha256,
                        revision=revision,
                        channels=record_view(),
                        alerts=[alert_result],
                        window=window,
                    )
                return _item(
                    kind=kind,
                    period=period,
                    item_state="blocked",
                    reason=reason,
                    gate=gate,
                    source_sha256=source_sha256,
                    revision=revision,
                    channels=record_view(),
                    alerts=[alert_result],
                    window=window,
                )
            return _item(
                kind=kind,
                period=period,
                item_state="waiting_for_complete_month",
                reason=(
                    f"monthly {period} is {completeness} before completion deadline "
                    f"{deadline.isoformat()}{gap}; retry on the next run, no alert"
                ),
                gate=gate,
                source_sha256=source_sha256,
                revision=revision,
                channels=record_view(),
                window=window,
            )

    # ---- quality gate (never bypassed by --force/--dry-run) -------------- #
    if not decision.passed:
        reasons = "; ".join(decision.reasons) or "quality gate failed"
        alert_result, write_error = _emit_alert(
            state=state,
            state_path=state_path,
            alert_client=alert_client,
            key=gate_alert_key(kind, period, source_sha256),
            category="gate",
            kind=kind,
            period=period,
            detail=reasons,
            run_id=run_id,
            dry_run=dry_run,
        )
        blocked_item = _item(
            kind=kind,
            period=period,
            item_state="blocked",
            reason=f"quality gate failed: {_clip(reasons)}",
            gate=gate,
            source_sha256=source_sha256,
            revision=revision,
            channels=record_view(),
            alerts=[alert_result],
            window=window,
        )
        if write_error is not None:
            blocked_item["state"] = "failed"
            blocked_item["error"] = write_error
            blocked_item["reason"] = write_error
        return blocked_item

    assert payload is not None and source_sha256 is not None
    if revision is None:
        detail = "source payload has no positive integer revision"
        alert_result, write_error = _emit_alert(
            state=state,
            state_path=state_path,
            alert_client=alert_client,
            key=gate_alert_key(kind, period, source_sha256),
            category="gate",
            kind=kind,
            period=period,
            detail=detail,
            run_id=run_id,
            dry_run=dry_run,
        )
        return _item(
            kind=kind,
            period=period,
            item_state="failed" if write_error is not None else "blocked",
            reason=write_error or detail,
            error=write_error,
            gate=gate,
            source_sha256=source_sha256,
            revision=None,
            channels=record_view(),
            alerts=[alert_result],
            window=window,
        )

    # ---- materials (texts + PNG) ---------------------------------------- #
    materials_needed = needs_materials(
        record,
        revision=revision,
        source_sha256=source_sha256,
        replace=replace,
        configured=configured,
    )
    materials: DigestMaterials | None = None
    image_written: str | None = None
    images_written: list[str] = []
    if materials_needed or image_out is not None:
        try:
            materials = _build_materials(kind, period, payload)
        except Exception as exc:  # noqa: BLE001 - render/text problems are reportable
            detail = f"materials: {exc.__class__.__name__}: {exc}"
            alert_result, write_error = _emit_alert(
                state=state,
                state_path=state_path,
                alert_client=alert_client,
                key=materials_alert_key(kind, period, revision, source_sha256),
                category="materials_error",
                kind=kind,
                period=period,
                detail=detail,
                run_id=run_id,
                dry_run=dry_run,
            )
            return _item(
                kind=kind,
                period=period,
                item_state="failed",
                reason=write_error or detail,
                error=write_error or detail,
                gate=gate,
                source_sha256=source_sha256,
                revision=revision,
                channels=record_view(),
                alerts=[alert_result],
                window=window,
            )
        if image_out is not None:
            if materials.telegram_series:
                slots = tuple(post.slot for post in materials.telegram_series)
                targets = series_image_targets(
                    image_out, kind, period, slots, multiple=multiple_targets
                )
                for target_path, post in zip(targets, materials.telegram_series, strict=True):
                    image_error = _write_image(target_path, post.image_png)
                    if image_error is not None:
                        return _item(
                            kind=kind,
                            period=period,
                            item_state="failed",
                            reason=image_error,
                            error=image_error,
                            gate=gate,
                            source_sha256=source_sha256,
                            revision=revision,
                            channels=record_view(),
                            window=window,
                        )
                    images_written.append(str(target_path))
                image_written = images_written[0] if images_written else None
            else:
                target = image_target(image_out, kind, period, multiple=multiple_targets)
                image_error = _write_image(target, materials.image_png)
                if image_error is not None:
                    return _item(
                        kind=kind,
                        period=period,
                        item_state="failed",
                        reason=image_error,
                        error=image_error,
                        gate=gate,
                        source_sha256=source_sha256,
                        revision=revision,
                        channels=record_view(),
                        window=window,
                    )
                image_written = str(target)
                images_written = [image_written]

    # ---- apply (state machine + channel publication) --------------------- #
    outcome = apply_digest(
        state=state,
        state_path=state_path,
        kind=kind,
        period=period,
        revision=revision,
        source_sha256=source_sha256,
        materials=materials,
        now_iso=now_iso,
        run_id=run_id,
        dry_run=dry_run,
        replace=replace,
        telegram_client=telegram_client,
        facebook_client=facebook_client,
        alert_client=alert_client,
    )
    return _item(
        kind=kind,
        period=period,
        item_state=outcome.item_state,
        reason=outcome.reason,
        error=outcome.error,
        gate=gate,
        source_sha256=source_sha256,
        revision=revision,
        channels=outcome.channels,
        alerts=outcome.alerts,
        would_publish=outcome.would_publish,
        post_publish_change=outcome.post_publish_change,
        window=window,
        state_changed=outcome.state_changed,
        image_out=image_written,
        image_outs=images_written,
    )


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
def run_stats_digest(
    *,
    kind: str = "auto",
    period: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    replace: bool = False,
    now: datetime,
    state_dir: Path,
    source: StatsSource,
    telegram_client: TelegramTextClient | None = None,
    facebook_client: FacebookClient | None = None,
    alert_client: TelegramTextClient | None = None,
    report_out: Path | None = None,
    image_out: Path | None = None,
    monthly_grace_days: int = DEFAULT_MONTHLY_GRACE_DAYS,
    monthly_start_period: str | None = DEFAULT_MONTHLY_START_PERIOD,
) -> DigestRunResult:
    """Run the stats-digest pipeline once and return its report and exit code.

    ``now`` is the fixed run clock (naive values are interpreted as Europe/Kyiv
    wall time).  See the module docstring for the full semantics; the report
    shape is documented in the project docs and is stable for the workflow.
    """
    now_kyiv = normalize_now(now)
    started = now_kyiv
    run_id = RunContext.fix(now=now_kyiv).run_id()
    now_iso = iso(now_kyiv)
    state_dir = Path(state_dir)
    state_path = state_dir / DIGEST_STATE_FILENAME
    dry_run = bool(dry_run)
    force = bool(force)
    replace = bool(replace)
    monthly_start_error: str | None = None
    try:
        normalized_start_period = normalize_monthly_start_period(monthly_start_period)
    except ValueError as exc:
        monthly_start_error = str(exc)
        normalized_start_period = None

    report: dict[str, Any] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "command": "stats-digest",
        "run_id": run_id,
        "started_at": iso(started),
        "finished_at": iso(started),
        "duration_ms": 0,
        "mode": kind,
        "requested_period": period,
        "dry_run": dry_run,
        "force": force,
        "replace": replace,
        "monthly_grace_days": int(monthly_grace_days),
        "monthly_start_period": normalized_start_period,
        "result": "failed",
        "exit_code": 1,
        "last_weekly": None,
        "last_monthly": None,
        "alerts": [],
        "items": [],
    }

    items: list[dict[str, Any]] = []
    top_alerts: list[dict[str, Any]] = []
    state: dict[str, Any] | None = None

    try:
        if monthly_start_error is not None:
            raise ValueError(monthly_start_error)
        targets, automatic = resolve_targets(kind, period, now_kyiv.date())
    except ValueError as exc:
        items.append(
            _item(kind=str(kind), period=period or "", item_state="failed", reason=str(exc))
        )
    else:
        try:
            state = load_digest_state(state_path)
        except (StateCorrupt, PublisherError, OSError) as exc:
            state_error = f"state: {exc}"
            top_alerts.append(
                dispatch_alert(
                    state=None,
                    alert_client=alert_client,
                    key=None,
                    category="state_corrupt",
                    text=alert_text(
                        "state_corrupt",
                        kind=str(kind),
                        period=period or "—",
                        detail=msg("stats_digest.alerts.state_corrupt", error=state_error),
                        run_id=run_id,
                    ),
                    dry_run=dry_run,
                )
            )
            for target_kind, target_period in targets:
                items.append(
                    _item(
                        kind=target_kind,
                        period=target_period,
                        item_state="failed",
                        reason=state_error,
                        error=state_error,
                    )
                )
        else:
            multiple_targets = len(targets) > 1
            # The bootstrap cutoff is an automatic-selection guard only:
            # explicit --kind monthly or --period requests are never filtered.
            bootstrap_cutoff = (
                normalized_start_period if str(kind) == "auto" and period is None else None
            )
            for target_kind, target_period in targets:
                items.append(
                    _run_item(
                        kind=target_kind,
                        period=target_period,
                        automatic=automatic,
                        state=state,
                        state_path=state_path,
                        now_kyiv=now_kyiv,
                        now_iso=now_iso,
                        run_id=run_id,
                        source=source,
                        dry_run=dry_run,
                        force=force,
                        replace=replace,
                        telegram_client=telegram_client,
                        facebook_client=facebook_client,
                        alert_client=alert_client,
                        image_out=image_out,
                        multiple_targets=multiple_targets,
                        monthly_grace_days=monthly_grace_days,
                        monthly_start_period=bootstrap_cutoff,
                    )
                )

    finished = datetime.now(KYIV)
    if finished < started:
        finished = started
    result = _aggregate_result(items, dry_run=dry_run)
    exit_code = 0 if result in OK_RESULTS else 1
    report.update(
        {
            "finished_at": iso(finished),
            "duration_ms": max(0, int((finished - started).total_seconds() * 1000)),
            "result": result,
            "exit_code": exit_code,
            "last_weekly": state.get("last_weekly") if isinstance(state, dict) else None,
            "last_monthly": state.get("last_monthly") if isinstance(state, dict) else None,
            "alerts": top_alerts + [alert for item in items for alert in item.get("alerts", [])],
            "items": items,
        }
    )

    target = _report_target(report_out, state_dir, dry_run)
    if target is not None:
        write_error = _write_report(target, report)
        if write_error is not None:
            report["report_error"] = write_error
            report["result"] = "failed"
            report["exit_code"] = 1
            exit_code = 1
    return DigestRunResult(report=report, exit_code=exit_code)
