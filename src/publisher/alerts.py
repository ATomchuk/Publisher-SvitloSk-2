"""Administrator alerts (TZ section 9.2).

One short Telegram message per run when something needs the owner's
attention. Critical: source manifest unavailable/invalid, state
unavailable, ``unknown_outcome`` creations. Significant: frozen
materials (failed updates, graphics/QR refusal, unremoved expired
forecast), dataset errors, ``unparsed_notice``. The message carries
only the reason category, the frozen material keys and the run id —
never tokens, chat ids or raw internal error text.

Sending is best-effort: an alert failure must never fail the run, and
the alert send itself is a creation call, so it is never retried.
"""

from __future__ import annotations

import html
from collections.abc import Sequence
from typing import Any, Protocol

from publisher.errors import PublisherError

ALERT_MODES = frozenset({"full", "telegram-only", "feed-only", "facebook-only"})
MAX_LISTED = 5
#: Statuses that do not need an alert on their own (TZ 2.6): a waiting slice is
#: expected until the source publishes, an expired GPV is simply past its date
#: and the dependent freeze (if any) is reported separately.
ADDRESS_QUIET_STATUSES = frozenset({"ok", "waiting"})
GPV_QUIET_STATUSES = frozenset({"initial", "updated", "canceled", "waiting", "expired"})


class AlertSender(Protocol):
    """Minimal surface needed to deliver one alert message."""

    def send_message(self, text: str) -> str: ...


def _fmt_keys(keys: Sequence[str]) -> str:
    shown = list(keys[:MAX_LISTED])
    text = ", ".join(html.escape(key) for key in shown)
    if len(keys) > MAX_LISTED:
        text += f" та інші ({len(keys) - MAX_LISTED})"
    return text


def _categorize_fatal(fatal_error: str | None) -> str:
    """Map an internal fatal error to a secret-free reason category."""
    if fatal_error is None:
        return "запуск завершився невдало (подробиці — у run-report.json)"
    if fatal_error.startswith("state:"):
        return "пам'ять станів недоступна або пошкоджена"
    if fatal_error.startswith("feed:"):
        return "помилка побудови каналу даних"
    return "дані джерела недоступні чи невалідні (маніфест)"


def _unconfirmed_datasets(datasets: dict[str, Any]) -> list[str]:
    """Used datasets whose status is neither confirmed nor a quiet waiting state."""
    unconfirmed: list[str] = []
    for key, entry in datasets.items():
        if not isinstance(entry, dict) or entry.get("error") is not None:
            continue
        status = entry.get("status")
        allowed = GPV_QUIET_STATUSES if str(key).startswith("gpv/") else ADDRESS_QUIET_STATUSES
        if status not in allowed:
            unconfirmed.append(f"{key} ({status})")
    return unconfirmed


def build_alert(report: dict[str, Any], fatal_error: str | None = None) -> str | None:
    """Build the §9.2 alert text for a run report, or None when all is well."""
    critical: list[str] = []
    significant: list[str] = []

    unknown = [str(key) for key in report.get("unknown_outcomes") or []]
    if unknown:
        critical.append(
            f"невідомий результат створення матеріалів: {_fmt_keys(unknown)} — "
            "потрібна ручна звірка каналу"
        )
    if report.get("result") == "failed":
        critical.append(_categorize_fatal(fatal_error))

    datasets = report.get("datasets") or {}
    error_keys = [
        str(key)
        for key, entry in datasets.items()
        if isinstance(entry, dict) and entry.get("error") is not None
    ]
    if error_keys and report.get("result") != "failed":
        significant.append(f"помилки наборів даних: {_fmt_keys(error_keys)}")
    unparsed = [
        str(key)
        for key, entry in datasets.items()
        if isinstance(entry, dict) and entry.get("unparsed_notice")
    ]
    if unparsed:
        significant.append(f"unparsed_notice у наборах: {_fmt_keys(unparsed)} — розбір неповний")
    unconfirmed = _unconfirmed_datasets(datasets if isinstance(datasets, dict) else {})
    if unconfirmed and report.get("result") != "failed":
        significant.append(f"набори даних не підтверджені: {_fmt_keys(unconfirmed)}")

    frozen = [str(key) for key in report.get("frozen_materials") or []]
    if frozen:
        significant.append(f"заморожені матеріали: {_fmt_keys(frozen)}")

    if not critical and not significant:
        return None
    level = "КРИТИЧНО" if critical else "УВАГА"
    lines = [f"<b>SvitloSk паблішер — {level}</b>"]
    lines.extend(f"• {line}" for line in critical + significant)
    lines.append(f"Запуск: {html.escape(str(report.get('run_id', '?')))}")
    return "\n".join(lines)


def notify_alert(
    report: dict[str, Any], sender: AlertSender, fatal_error: str | None = None
) -> str:
    """Send the alert for one report; returns ``no-alert``/``sent``/``failed``."""
    text = build_alert(report, fatal_error)
    return notify_alert_text(text, sender)


def notify_alert_text(text: str | None, sender: AlertSender) -> str:
    """Send a prebuilt alert text; returns ``no-alert``/``sent``/``failed``."""
    if text is None:
        return "no-alert"
    try:
        sender.send_message(text)
    except PublisherError:
        return "failed"
    return "sent"
