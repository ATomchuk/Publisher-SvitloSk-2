"""Cheap manifest fingerprint gate for the publisher workflow (TZ section 8).

Compares sha256 of the six used datasets in the live parser manifest with
the previous run report stored on the state branch. Prints GitHub Actions
outputs (``changed=true|false`` and ``reason=...``) to stdout; the reason
also goes to stderr so it stays visible in step logs.

The hash comparison alone is not time-aware: at 12:00 Europe/Kyiv the
desired material set grows (the forecast set for tomorrow, TZ section 5)
even when every dataset sha is unchanged since the last pre-noon run.
The gate therefore also forces a run while the state has no published
cover for the relevant day -- tomorrow's cover after 12:00, today's
cover before 12:00 (rollover). Without this, a single dropped or
delayed 12:00-12:30 window run would leave the forecast unpublished
until the next data change (observed live on 2026-12-15).

The 20:00-20:30 window is the evening GPV check: after 20:00 a still
``waiting`` GPV for tomorrow must freeze with one alert, even when no
dataset changed. Before this window existed the 2026-12-18 alert only
went out at 21:07, when the parser happened to update planned data.
After 20:30 the state-aware ``gpv_pending`` reason keeps forcing the heavy
phase on every run until tomorrow's GPV is published (or the day rolls
over), so a missed or delayed run inside the window cannot postpone the
freeze and alert indefinitely.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

USED_KEYS = (
    "emergency/today",
    "emergency/tomorrow",
    "planned/today",
    "planned/tomorrow",
    "gpv/today",
    "gpv/tomorrow",
)
DEFAULT_MANIFEST_URL = (
    "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/data/data/manifest.json"
)
KYIV = ZoneInfo("Europe/Kyiv")


def _manifest_shas(url: str) -> dict[str, str] | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed https URL
            manifest = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    datasets = manifest.get("datasets")
    if not isinstance(datasets, dict):
        return None
    result: dict[str, str] = {}
    for key in USED_KEYS:
        entry = datasets.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("sha256"), str):
            result[key] = entry["sha256"]
    return result


def _read_previous_report(report_path: str | None) -> dict[str, Any] | None:
    if not report_path:
        return None
    try:
        with open(report_path, encoding="utf-8") as handle:
            report = json.loads(handle.read())
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) else None


def _previous_shas(report_path: str | None) -> dict[str, str] | None:
    report = _read_previous_report(report_path)
    if report is None:
        return None
    datasets = report.get("datasets")
    if not isinstance(datasets, dict):
        return None
    result: dict[str, str] = {}
    for key in USED_KEYS:
        entry = datasets.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("sha256"), str):
            result[key] = entry["sha256"]
    return result


def _in_gate_window(now: datetime) -> bool:
    return now.hour in (0, 12, 20) and now.minute < 30


def _previous_run_ok_in_window(report_path: str | None, now: datetime) -> bool:
    """True when a successful heavy run already finished in this gate window.

    Inside the midnight/noon/evening windows the gate used to force the heavy
    phase on every trigger. After one ``ok`` run in the same half-hour window
    and unchanged dataset hashes there is nothing new to publish; pending state
    reasons (``today_pending``/``forecast_pending``/``gpv_pending``) still force
    a retry below. A failed/partial/dry-run report or a missing/invalid
    timestamp never suppresses the gate.
    """
    if not _in_gate_window(now):
        return False
    report = _read_previous_report(report_path)
    if report is None or report.get("result") != "ok":
        return False
    if report.get("mode") == "dry-run":
        return False
    raw_finished = report.get("finished_at")
    if not isinstance(raw_finished, str):
        return False
    try:
        finished = datetime.fromisoformat(raw_finished)
    except ValueError:
        return False
    if finished.tzinfo is None:
        return False
    now_kyiv = now.astimezone(KYIV) if now.tzinfo is not None else now.replace(tzinfo=KYIV)
    finished_kyiv = finished.astimezone(KYIV)
    window_start = now_kyiv.replace(minute=0, second=0, microsecond=0)
    window_end = window_start + timedelta(minutes=30)
    return window_start <= finished_kyiv < window_end and finished_kyiv <= now_kyiv


def _state_covers(state_path: str | None) -> dict[str, bool] | None:
    """Map material_key -> has published remote id, from the state file.

    Returns None when the state is unavailable/unparsable, so the caller
    falls back to the plain hash/time-window logic.
    """
    if not state_path:
        return None
    try:
        with open(state_path, encoding="utf-8") as handle:
            state = json.loads(handle.read())
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict):
        return None
    materials = state.get("materials")
    if not isinstance(materials, list):
        return None
    covers: dict[str, bool] = {}
    for record in materials:
        if not isinstance(record, dict):
            continue
        key = record.get("material_key")
        if not isinstance(key, str):
            continue
        remote_id = record.get("remote_id")
        covers[key] = isinstance(remote_id, str) and bool(remote_id)
    return covers


def _pending_reason(now: datetime, covers: dict[str, bool] | None) -> str | None:
    """Reason to force a run while the relevant day's cover is unpublished.

    After 12:00 Europe/Kyiv the forecast set for tomorrow must exist
    (``forecast_pending``); before 12:00 today's journal must exist
    (``today_pending``, covers the midnight rollover), including the
    Facebook cover post when Facebook materials are in use at all.
    After 20:00 tomorrow's GPV must be published too (``gpv_pending``);
    the heavy phase is forced on every run until the GPV appears.
    """
    if covers is None:
        return None
    if now.hour >= 12:
        target = now.date() + timedelta(days=1)
        # ADR-0002: the forecast set has its own key space, so the pending
        # forecast cover is telegram:forecast:cover:<tomorrow>.
        telegram_key = f"telegram:forecast:cover:{target.isoformat()}"
        facebook_key = f"facebook:forecast_post:{target.isoformat()}"
        reason = "forecast_pending"
    else:
        target = now.date()
        telegram_key = f"telegram:cover:{target.isoformat()}"
        facebook_key = f"facebook:cover_post:{target.isoformat()}"
        reason = "today_pending"
    if not covers.get(telegram_key, False):
        return reason
    facebook_used = any(key.startswith("facebook:") for key in covers)
    if facebook_used and not covers.get(facebook_key, False):
        return reason
    if now.hour >= 20:
        gpv_telegram = f"telegram:forecast:gpv:{target.isoformat()}"
        gpv_facebook = f"facebook:forecast_gpv:{target.isoformat()}"
        if not covers.get(gpv_telegram, False):
            return "gpv_pending"
        if facebook_used and not covers.get(gpv_facebook, False):
            return "gpv_pending"
    return None


def main(
    argv: list[str] | None = None,
    *,
    now: datetime | None = None,
    fetch_shas: Callable[[str], dict[str, str] | None] = _manifest_shas,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-url", default=DEFAULT_MANIFEST_URL)
    parser.add_argument("--previous-report", default=None)
    parser.add_argument("--previous-state", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    force = args.force or os.environ.get("PUBLISHER_FORCE") == "true"
    now_kyiv = now or datetime.now(KYIV)
    current = fetch_shas(args.manifest_url)
    previous = _previous_shas(args.previous_report)
    covers = _state_covers(args.previous_state)
    pending = _pending_reason(now_kyiv, covers)

    if force:
        changed, reason = True, "forced"
    elif current is None:
        changed, reason = True, "manifest_unavailable"
    elif previous is None:
        changed, reason = True, "no_previous_report"
    elif _in_gate_window(now_kyiv) and not (
        covers is not None and _previous_run_ok_in_window(args.previous_report, now_kyiv)
    ):
        changed, reason = True, "time_gate"
    elif current != previous:
        changed, reason = True, "datasets_changed"
    elif pending is not None:
        changed, reason = True, pending
    else:
        changed, reason = False, "datasets_unchanged"

    print(f"changed={'true' if changed else 'false'}")
    print(f"reason={reason}")
    print(f"fingerprint: changed={changed} reason={reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
