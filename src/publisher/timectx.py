"""Run time context (TZ section 6.3): fix now/today/tomorrow once per run."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")


@dataclass(frozen=True)
class RunContext:
    """Immutable time snapshot for one run; never re-read inside a run."""

    now: datetime
    today: date
    tomorrow: date

    @classmethod
    def fix(cls, *, now: datetime | None = None, today: date | None = None) -> RunContext:
        """Fix the run clock in Europe/Kyiv (optionally overriding today's date)."""
        current = (now or datetime.now(KYIV)).astimezone(KYIV)
        resolved_today = today or current.date()
        return cls(now=current, today=resolved_today, tomorrow=resolved_today + timedelta(days=1))

    def run_id(self) -> str:
        """Unique run identifier derived from the fixed run clock."""
        stamp = self.now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        return f"{stamp}-{uuid.uuid4().hex[:8]}"


def parse_dt(value: str | None) -> datetime | None:
    """Parse an ISO-8601 datetime; naive values are assumed Europe/Kyiv."""
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KYIV)
    return parsed


def iso(value: datetime) -> str:
    """Serialize a datetime as ISO-8601 in its own offset."""
    return value.isoformat()
