"""Freshness watchdog for the public data feed (ADR-0005).

Scheduled every 30 minutes by ``.github/workflows/watchdog.yml``. The signal is
the public ``meta.json`` of the ``feed`` branch: ``generated_at`` (heartbeat of
the last successful run that rebuilt the feed) and ``publisher.result``. A
fingerprint gate that skips the heavy phase can no longer look "fresh", because
the feed itself carries the heartbeat.

If the feed is older than ``freshness.stale_after_minutes`` (default 90), the
source manifest is older than ``--max-data-age-minutes`` (default 360), or the
last run failed, the watchdog sends one Telegram message to the administrator
chat (when configured) and exits 1 so the watchdog run itself shows as failed.
Exit 2 means the check could not be performed at all (unreadable or invalid
``meta.json``) and also sends a Telegram alert without raw error details.
Repeat alerts are suppressed when the previous completed run of
``--dedup-workflow`` already failed (fail-open).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

TELEGRAM_BASE = "https://api.telegram.org/bot"
META_URL_TEMPLATE = "https://raw.githubusercontent.com/{repo}/feed/data/meta.json"
WORKFLOW_RUNS_URL_TEMPLATE = "https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs?status=completed&per_page=5"
DEFAULT_STALE_AFTER_MINUTES = 90
DEFAULT_MAX_DATA_AGE_MINUTES = 360
DEFAULT_FETCH_RETRIES = 3
DEFAULT_FETCH_BACKOFF_SECONDS: tuple[float, ...] = (2.0, 4.0, 8.0)


def _parse_timestamp(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def parse_generated_at(payload: Any) -> datetime | None:
    """Extract the heartbeat timestamp from a ``meta.json`` payload."""
    if not isinstance(payload, dict):
        return None
    return _parse_timestamp(payload.get("generated_at"))


def meta_stale_after_minutes(meta: dict[str, Any] | None, fallback: int) -> int:
    """Read ``freshness.stale_after_minutes`` from the feed, else the fallback."""
    if isinstance(meta, dict):
        freshness = meta.get("freshness")
        if isinstance(freshness, dict):
            value = freshness.get("stale_after_minutes")
            if isinstance(value, int) and value > 0:
                return value
    return fallback


def evaluate(
    meta: Any,
    now: datetime,
    threshold_minutes: int | None = None,
    max_data_age_minutes: int | None = DEFAULT_MAX_DATA_AGE_MINUTES,
) -> tuple[bool, list[str]]:
    """Return ``(is_stale, reasons)`` for a ``meta.json`` payload."""
    generated = parse_generated_at(meta)
    if generated is None:
        return True, ["у meta.json немає коректного generated_at"]
    threshold = (
        threshold_minutes
        if threshold_minutes is not None
        else meta_stale_after_minutes(
            meta if isinstance(meta, dict) else None, DEFAULT_STALE_AFTER_MINUTES
        )
    )
    age_minutes = (now.astimezone(UTC) - generated).total_seconds() / 60
    reasons: list[str] = []
    if age_minutes > threshold:
        reasons.append(f"дані каналу оновлено {int(age_minutes)} хв тому (поріг {threshold} хв)")
    publisher = meta.get("publisher") if isinstance(meta, dict) else None
    result = publisher.get("result") if isinstance(publisher, dict) else None
    if result in {"failed", "partial"}:
        reasons.append(f"останній запуск завершився з result={result}")
    raw_data_age = publisher.get("data_age_seconds") if isinstance(publisher, dict) else None
    if (
        max_data_age_minutes is not None
        and max_data_age_minutes > 0
        and isinstance(raw_data_age, (int, float))
        and not isinstance(raw_data_age, bool)
    ):
        data_age_minutes = raw_data_age / 60
        if data_age_minutes > max_data_age_minutes:
            reasons.append(
                f"дані парсера не оновлювалися {int(data_age_minutes)} хв "
                f"(поріг {max_data_age_minutes} хв)"
            )
    return bool(reasons), reasons


def build_alert_text(age_minutes: float, threshold_minutes: int, reasons: list[str]) -> str:
    """Plain-text admin message for a stale or failing data feed."""
    lines = [
        "SvitloSk паблішер — СТОРОЖ КАНАЛУ ДАНИХ",
        f"Останній heartbeat: {int(age_minutes)} хв тому (поріг {threshold_minutes} хв).",
    ]
    for reason in reasons:
        lines.append(f"Причина: {reason}.")
    lines.append(
        "Перевірте запуски publisher.yml, гілку feed і живі канали; "
        "за потреби запустіть full вручну."
    )
    return "\n".join(lines)


def build_error_alert_text(reason: str) -> str:
    """Plain-text admin message when the watchdog cannot inspect meta.json."""
    return "\n".join(
        [
            "SvitloSk паблішер — СТОРОЖ КАНАЛУ ДАНИХ",
            "Перевірку не вдалося виконати.",
            f"Причина: {reason}.",
            "Перевірте доступність гілки feed (data/meta.json) і запуски publisher.yml.",
        ]
    )


def _is_retryable_fetch_error(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, (urllib.error.URLError, TimeoutError, OSError))


def fetch_meta(
    url: str,
    *,
    retries: int = DEFAULT_FETCH_RETRIES,
    backoff_seconds: tuple[float, ...] = DEFAULT_FETCH_BACKOFF_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """GET the public feed ``meta.json`` (no token required), retrying transient errors."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "publisher-svitlosk2-watchdog"},
    )
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed public host
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("meta.json is not a JSON object")
            return payload
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < retries and _is_retryable_fetch_error(exc) and backoff_seconds:
                delay = backoff_seconds[min(attempt, len(backoff_seconds) - 1)] * random.uniform(
                    0.8, 1.2
                )
                sleep(delay)
                continue
            raise
    raise ValueError("retries must be non-negative")


def send_telegram(bot_token: str, chat_id: str, text: str) -> bool:
    """POST one plain-text message to the admin chat; False on any failure."""
    body = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    request = urllib.request.Request(
        f"{TELEGRAM_BASE}{bot_token}/sendMessage",
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "publisher-svitlosk2-watchdog"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed API host
            result = json.loads(response.read().decode("utf-8"))
    except Exception:
        return False
    return isinstance(result, dict) and result.get("ok") is True


def fetch_previous_run_failed(
    repo: str,
    workflow: str,
    token: str,
    current_run_id: str = "",
) -> bool:
    """Return True if the latest completed run of ``workflow`` failed (fail-open)."""
    url = WORKFLOW_RUNS_URL_TEMPLATE.format(repo=repo, workflow=workflow)
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "publisher-svitlosk2-watchdog",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - fixed API host
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return False
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(runs, list):
        return False
    for run in runs:
        if not isinstance(run, dict):
            continue
        if current_run_id and str(run.get("id", "")) == str(current_run_id):
            continue
        if run.get("status") != "completed":
            continue
        return run.get("conclusion") == "failure"
    return False


FetchMeta = Callable[[str], dict[str, Any]]
SendTelegram = Callable[[str, str, str], bool]
PreviousRunFailed = Callable[[str, str, str, str], bool]


def _notify_admin(
    text: str,
    *,
    no_notify: bool,
    no_dedup: bool,
    repo: str,
    dedup_workflow: str,
    gh_token: str,
    current_run_id: str,
    check_previous_failed: PreviousRunFailed,
    send_telegram_msg: SendTelegram,
) -> None:
    if no_notify:
        return
    if (
        not no_dedup
        and repo
        and dedup_workflow
        and gh_token
        and check_previous_failed(repo, dedup_workflow, gh_token, current_run_id)
    ):
        print("watchdog: admin alert suppressed (previous run already failed)")
        return
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    admin_chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")
    if bot_token and admin_chat_id:
        sent = send_telegram_msg(bot_token, admin_chat_id, text)
        print(f"watchdog: admin alert {'sent' if sent else 'failed'}")
    else:
        print("watchdog: admin alert not configured (TELEGRAM_* env missing)")


def main(
    argv: list[str] | None = None,
    *,
    fetch_meta_payload: FetchMeta = fetch_meta,
    send_telegram_msg: SendTelegram = send_telegram,
    check_previous_failed: PreviousRunFailed = fetch_previous_run_failed,
    now: datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument(
        "--meta-url",
        default="",
        help="override the public meta.json URL (default: raw feed branch of --repo)",
    )
    parser.add_argument(
        "--threshold-minutes",
        type=int,
        default=None,
        help="override freshness.stale_after_minutes from the feed",
    )
    parser.add_argument(
        "--max-data-age-minutes",
        type=int,
        default=DEFAULT_MAX_DATA_AGE_MINUTES,
        help="max source manifest age in minutes (0 disables)",
    )
    parser.add_argument(
        "--dedup-workflow",
        default="",
        help="workflow filename to suppress repeat alerts after a failed run",
    )
    parser.add_argument(
        "--no-dedup",
        action="store_true",
        help="send alert even if the previous workflow run failed",
    )
    parser.add_argument("--no-notify", action="store_true", help="check only, do not message")
    args = parser.parse_args(argv)

    url = args.meta_url or (META_URL_TEMPLATE.format(repo=args.repo) if args.repo else "")
    if not url:
        print("watchdog: repository slug missing (--repo or GITHUB_REPOSITORY)", file=sys.stderr)
        return 2

    gh_token = os.environ.get("GITHUB_TOKEN", "")
    current_run_id = os.environ.get("GITHUB_RUN_ID", "")

    def notify(text: str) -> None:
        _notify_admin(
            text,
            no_notify=args.no_notify,
            no_dedup=args.no_dedup,
            repo=args.repo,
            dedup_workflow=args.dedup_workflow,
            gh_token=gh_token,
            current_run_id=current_run_id,
            check_previous_failed=check_previous_failed,
            send_telegram_msg=send_telegram_msg,
        )

    try:
        meta = fetch_meta_payload(url)
    except Exception as exc:  # noqa: BLE001 - a failed check must be visible, not crash
        print(f"watchdog: cannot read feed meta: {exc.__class__.__name__}", file=sys.stderr)
        notify(build_error_alert_text("не вдалося прочитати meta.json каналу даних"))
        return 2

    current = now or datetime.now(UTC)
    generated = parse_generated_at(meta)
    if generated is None:
        print("watchdog: meta.json has no valid generated_at", file=sys.stderr)
        notify(build_error_alert_text("у meta.json немає коректного generated_at"))
        return 2
    age_minutes = (current.astimezone(UTC) - generated).total_seconds() / 60
    threshold = (
        args.threshold_minutes
        if args.threshold_minutes is not None
        else meta_stale_after_minutes(meta, DEFAULT_STALE_AFTER_MINUTES)
    )
    stale, reasons = evaluate(
        meta,
        current,
        threshold,
        max_data_age_minutes=args.max_data_age_minutes,
    )
    print(
        f"watchdog: feed heartbeat at {generated.isoformat()} "
        f"({age_minutes:.0f} min ago, threshold {threshold} min); stale={stale}"
    )
    if not stale:
        return 0

    notify(build_alert_text(age_minutes, threshold, reasons))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
