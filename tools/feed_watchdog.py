"""Freshness watchdog for the public data feed (ADR-0005).

Scheduled every 30 minutes by ``.github/workflows/watchdog.yml``. The signal is
the public ``meta.json`` of the ``feed`` branch: ``generated_at`` (heartbeat of
the last successful run that rebuilt the feed) and ``publisher.result``. A
fingerprint gate that skips the heavy phase can no longer look "fresh", because
the feed itself carries the heartbeat.

If the feed is older than ``freshness.stale_after_minutes`` (default 90) or the
last run failed, the watchdog sends one Telegram message to the administrator
chat (when configured) and exits 1 so the watchdog run itself shows as failed.
Exit 2 means the check could not be performed at all.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

TELEGRAM_BASE = "https://api.telegram.org/bot"
META_URL_TEMPLATE = "https://raw.githubusercontent.com/{repo}/feed/data/meta.json"
DEFAULT_STALE_AFTER_MINUTES = 90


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


def fetch_meta(url: str) -> dict[str, Any]:
    """GET the public feed ``meta.json`` (no token required)."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "publisher-svitlosk2-watchdog"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed public host
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("meta.json is not a JSON object")
    return payload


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


FetchMeta = Callable[[str], dict[str, Any]]
SendTelegram = Callable[[str, str, str], bool]


def main(
    argv: list[str] | None = None,
    *,
    fetch_meta_payload: FetchMeta = fetch_meta,
    send_telegram_msg: SendTelegram = send_telegram,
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
    parser.add_argument("--no-notify", action="store_true", help="check only, do not message")
    args = parser.parse_args(argv)

    url = args.meta_url or (META_URL_TEMPLATE.format(repo=args.repo) if args.repo else "")
    if not url:
        print("watchdog: repository slug missing (--repo or GITHUB_REPOSITORY)", file=sys.stderr)
        return 2

    try:
        meta = fetch_meta_payload(url)
    except Exception as exc:  # noqa: BLE001 - a failed check must be visible, not crash
        print(f"watchdog: cannot read feed meta: {exc.__class__.__name__}", file=sys.stderr)
        return 2

    current = now or datetime.now(UTC)
    generated = parse_generated_at(meta)
    if generated is None:
        print("watchdog: meta.json has no valid generated_at", file=sys.stderr)
        return 2
    age_minutes = (current.astimezone(UTC) - generated).total_seconds() / 60
    threshold = (
        args.threshold_minutes
        if args.threshold_minutes is not None
        else meta_stale_after_minutes(meta, DEFAULT_STALE_AFTER_MINUTES)
    )
    stale, reasons = evaluate(meta, current, threshold)
    print(
        f"watchdog: feed heartbeat at {generated.isoformat()} "
        f"({age_minutes:.0f} min ago, threshold {threshold} min); stale={stale}"
    )
    if not stale:
        return 0

    if not args.no_notify:
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        admin_chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")
        if bot_token and admin_chat_id:
            sent = send_telegram_msg(
                bot_token,
                admin_chat_id,
                build_alert_text(age_minutes, threshold, reasons),
            )
            print(f"watchdog: admin alert {'sent' if sent else 'failed'}")
        else:
            print("watchdog: admin alert not configured (TELEGRAM_* env missing)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
