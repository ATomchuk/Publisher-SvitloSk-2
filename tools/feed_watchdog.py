"""Freshness watchdog for the publisher workflow (TZ sections 8 and 9.2).

Scheduled every 30 minutes by ``.github/workflows/watchdog.yml``. The
signal is the last *launch* of the publisher workflow (GitHub Actions
API): scheduled and dispatched runs count even when the fingerprint
gate skips the heavy run. The public feed ``meta.json`` timestamp is
deliberately NOT the signal — it only changes when feed content
changes, so a quiet day would look like a dead publisher.

If no publisher run was launched for over the threshold (default
90 minutes, TZ section 9.2), the watchdog sends one Telegram message
to the administrator chat (when configured) and exits 1 so the
watchdog run itself shows as failed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import UTC, datetime
from typing import Any, Callable

API_BASE = "https://api.github.com"
TELEGRAM_BASE = "https://api.telegram.org/bot"
DEFAULT_WORKFLOW = "publisher.yml"
DEFAULT_THRESHOLD_MINUTES = 90


def parse_latest_run_created(payload: Any) -> datetime | None:
    """Extract ``created_at`` of the newest workflow run from an API payload."""
    if not isinstance(payload, dict):
        return None
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list) or not runs:
        return None
    first = runs[0]
    if not isinstance(first, dict):
        return None
    raw = first.get("created_at")
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC)


def is_stale(created: datetime, now: datetime, threshold_minutes: int) -> bool:
    """True when the last launch is older than the threshold."""
    age_seconds = (now.astimezone(UTC) - created.astimezone(UTC)).total_seconds()
    return age_seconds > threshold_minutes * 60


def build_alert_text(age_minutes: float, threshold_minutes: int) -> str:
    """Plain-text admin message for a stale publisher schedule."""
    return (
        "SvitloSk паблішер — СТОРОЖ\n"
        f"Останній запуск publisher.yml був {int(age_minutes)} хв тому "
        f"(понад {threshold_minutes} хв). Можливо, розклад запусків вимкнено "
        "або GitHub Actions недоступний; перевірте канал і запуски вручну."
    )


def fetch_latest_run_created(repo: str, workflow: str, token: str = "") -> datetime | None:
    """GET the newest run of ``workflow`` via the GitHub Actions API."""
    url = f"{API_BASE}/repos/{repo}/actions/workflows/{workflow}/runs?per_page=5"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "publisher-svitlosk2-watchdog",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed API host
        payload = json.loads(response.read().decode("utf-8"))
    return parse_latest_run_created(payload)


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


FetchRuns = Callable[[str, str, str], datetime | None]
SendTelegram = Callable[[str, str, str], bool]


def main(
    argv: list[str] | None = None,
    *,
    fetch_runs: FetchRuns = fetch_latest_run_created,
    send_telegram_msg: SendTelegram = send_telegram,
    now: datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--workflow", default=DEFAULT_WORKFLOW)
    parser.add_argument(
        "--threshold-minutes",
        type=int,
        default=int(os.environ.get("WATCHDOG_THRESHOLD_MINUTES", DEFAULT_THRESHOLD_MINUTES)),
    )
    parser.add_argument("--no-notify", action="store_true", help="check only, do not message")
    args = parser.parse_args(argv)

    if not args.repo:
        print("watchdog: repository slug missing (--repo or GITHUB_REPOSITORY)", file=sys.stderr)
        return 2
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    try:
        created = fetch_runs(args.repo, args.workflow, token)
    except Exception as exc:  # noqa: BLE001 - a failed check must be visible, not crash
        print(f"watchdog: cannot read workflow runs: {exc.__class__.__name__}", file=sys.stderr)
        return 2
    if created is None:
        print("watchdog: no publisher runs found", file=sys.stderr)
        return 2

    current = now or datetime.now(UTC)
    age_minutes = (current.astimezone(UTC) - created.astimezone(UTC)).total_seconds() / 60
    stale = is_stale(created, current, args.threshold_minutes)
    print(
        f"watchdog: last publisher run at {created.isoformat()} "
        f"({age_minutes:.0f} min ago); stale={stale}"
    )
    if not stale:
        return 0

    if not args.no_notify:
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        admin_chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")
        if bot_token and admin_chat_id:
            sent = send_telegram_msg(
                bot_token, admin_chat_id, build_alert_text(age_minutes, args.threshold_minutes)
            )
            print(f"watchdog: admin alert {'sent' if sent else 'failed'}")
        else:
            print("watchdog: admin alert not configured (TELEGRAM_* env missing)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
