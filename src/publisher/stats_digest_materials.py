"""Text materials for weekly and monthly statistical digests.

The module turns a *verified and complete* parser stats payload into three
publishable text artifacts: a short ``title``, an HTML Telegram photo caption
and a longer plain-text Facebook post.  It reads only structural fields of the
payload (never parser ``summary_text``) and raises :class:`ValueError` for a
partial, inconsistent or otherwise invalid payload, so an incomplete period can
never reach Telegram or Facebook.

All user-visible words live in ``messages/uk.yml`` under ``stats_digest.*``;
the module only formats numbers, dates and plural forms.  The same normalized
view (:func:`extract_digest_data`) feeds the Pillow card renderer in
:mod:`publisher.graphics.stats_digest`.

Traceability: REQ-STATS-006, INV-STATS-003.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

from publisher.messages import msg, msg_list
from publisher.stats_digest import period_bounds, validate_stats_payload
from publisher.telegram_materials import visible_len

StatsKind = Literal["weekly", "monthly"]

TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_TEXT_LIMIT = 4096
WEEKLY_TELEGRAM_SLOTS: tuple[str, ...] = ("summary", "gpv", "outages", "okrugs")
SUBQUEUE_ORDER: tuple[str, ...] = (
    "1.1",
    "1.2",
    "2.1",
    "2.2",
    "3.1",
    "3.2",
    "4.1",
    "4.2",
    "5.1",
    "5.2",
    "6.1",
    "6.2",
)
REPO_ROOT = Path(__file__).resolve().parents[2]
DESIGN_JSON = REPO_ROOT / "design" / "design.json"


@dataclass(frozen=True)
class DigestTexts:
    """Ready-to-publish digest texts (Telegram caption is Telegram HTML)."""

    title: str
    telegram_caption: str
    facebook_text: str


@dataclass(frozen=True)
class WeeklyTelegramPostText:
    """One post caption (and optional overflow text post) in the weekly Telegram series."""

    slot: str
    caption: str
    followup_text: str | None = None


@dataclass(frozen=True)
class SettlementDigestData:
    """One settlement row from a section's ``top_settlements`` list."""

    settlement: str
    total_house_hours: float
    events_count: int


@dataclass(frozen=True)
class SectionDigestData:
    """Normalized emergency/planned section values used by texts and the card."""

    avg_hours_per_house: float
    events_count: int
    unique_houses: int
    affected_pct: float
    total_house_hours: float
    peak_day: date | None
    top_settlements: tuple[SettlementDigestData, ...]
    affected_settlements: int = 0


@dataclass(frozen=True)
class GpvDayDigestData:
    """One GPV day (weekly bars). ``avg_outage_hours`` is None if unavailable."""

    day: date
    avg_outage_hours: float | None
    hours_by_subqueue: Mapping[str, float] | None = None


@dataclass(frozen=True)
class WeekDigestData:
    """One calendar fragment of a month (monthly bars)."""

    start: date
    end: date
    days: int
    avg_daily_hours: float
    gpv_avg_daily_hours: float | None


@dataclass(frozen=True)
class OkrugDigestData:
    """One okruh row from ``combined.by_okruh``."""

    name: str
    avg_hours_per_house: float
    affected_houses: int
    total_houses: int
    affected_pct: float
    okrug_id: str = ""


@dataclass(frozen=True)
class DigestData:
    """Normalized, validated view of a weekly/monthly stats payload."""

    kind: StatsKind
    period: str
    period_start: date
    period_end: date
    covered_days: int
    expected_days: int
    avg_hours_per_house: float
    avg_daily_hours: float
    total_house_hours: float
    total_registry_houses: int
    affected_houses: int
    affected_pct: float
    overlap_house_hours: float
    emergency: SectionDigestData
    planned: SectionDigestData
    gpv_avg_daily_hours: float
    gpv_covered_days: int
    gpv_days: tuple[GpvDayDigestData, ...]
    week_bars: tuple[WeekDigestData, ...]
    okrugs: tuple[OkrugDigestData, ...]
    gpv_peak_day: date | None
    gpv_peak_hours: float | None
    heaviest_week: WeekDigestData | None
    gpv_total_hours_by_subqueue: Mapping[str, float] | None = None
    gpv_houses_by_subqueue: Mapping[str, int] | None = None
    gpv_avg_hours_per_house: float | None = None
    gpv_affected_houses: int | None = None


# ---------------------------------------------------------------------------
# Number / date / plural formatting (Ukrainian conventions)
# ---------------------------------------------------------------------------


def format_int(value: int) -> str:
    """Format an integer with a space thousands separator: 14884 -> '14 884'."""
    return f"{int(value):,}".replace(",", " ")


def format_decimal(value: float, places: int = 1) -> str:
    """Format a number with a decimal comma and space thousands separator."""
    quantum = Decimal(1).scaleb(-places)
    rounded = Decimal(str(float(value))).quantize(quantum, rounding=ROUND_HALF_UP)
    return f"{rounded:,.{places}f}".replace(",", " ").replace(".", ",")


def format_pct(value: float) -> str:
    """Format a percentage value without the sign: 29.4 -> '29,4'."""
    return format_decimal(value)


def format_compact_hours(value: float) -> str:
    """Format hours stripping a trailing ',0': 41.0 -> '41', 47.5 -> '47,5'."""
    text = format_decimal(value, places=1)
    if text.endswith(",0"):
        return text[:-2]
    return text


def duration_parts(hours: float) -> tuple[int, int]:
    """Round hours to whole minutes and split into ``(whole_hours, minutes)``."""
    safe_hours = max(0.0, float(hours))
    total_minutes = int(
        (Decimal(str(safe_hours)) * Decimal(60)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    )
    return divmod(total_minutes, 60)


def format_duration_uk(hours: float) -> str:
    """Format hours as Ukrainian duration: '52 год', '42 хв', '7 год 30 хв'."""
    whole_hours, minutes = duration_parts(hours)
    if whole_hours == 0:
        return msg("stats_digest.duration.minutes_only", minutes=minutes)
    if minutes == 0:
        return msg("stats_digest.duration.hours_only", hours=whole_hours)
    return msg("stats_digest.duration.hours_minutes", hours=whole_hours, minutes=minutes)


def _select_plural(key: str, count: int) -> str:
    forms = msg_list(key)
    if len(forms) != 3:
        raise ValueError(f"plural catalog entry {key!r} must have three forms")
    mod10 = count % 10
    mod100 = count % 100
    if mod10 == 1 and mod100 != 11:
        form = forms[0]
    elif 2 <= mod10 <= 4 and not 12 <= mod100 <= 14:
        form = forms[1]
    else:
        form = forms[2]
    return form.format(n=format_int(count))


def plural_events(count: int) -> str:
    """Ukrainian plural label for an event count ('1 подія', '2 події', '5 подій')."""
    return _select_plural("stats_digest.plural.events", count)


def plural_houses(count: int) -> str:
    """Ukrainian plural label for a house count ('1 будинок', '2 будинки')."""
    return _select_plural("stats_digest.plural.houses", count)


def plural_days(count: int) -> str:
    """Ukrainian plural label for a day count ('1 доба', '2 доби', '5 діб')."""
    return _select_plural("stats_digest.plural.days", count)


def plural_settlements(count: int) -> str:
    """Ukrainian plural label for a settlement count."""
    return _select_plural("stats_digest.plural.settlements", count)


def plural_word(category: Literal["events", "houses", "settlements"], count: int) -> str:
    """Return just the inflected Ukrainian noun without the number prefix."""
    return _select_plural(f"stats_digest.plural.{category}_word", count)


def _months_nominative() -> tuple[str, ...]:
    return msg_list("stats_digest.months_nominative")


def _months_genitive() -> tuple[str, ...]:
    return msg_list("stats_digest.months_genitive")


def _weekdays_short() -> tuple[str, ...]:
    return msg_list("stats_digest.weekdays_short")


def _month_name_genitive(month: int) -> str:
    names = _months_genitive()
    if not 1 <= month <= 12:
        raise ValueError(f"invalid month number: {month}")
    return names[month - 1]


def day_month_label(value: date) -> str:
    """Genitive date without a year: 2026-12-17 -> '17 грудня'."""
    return msg(
        "stats_digest.day_month",
        day=value.day,
        month=_month_name_genitive(value.month),
    )


def weekday_label(value: date) -> str:
    """Short Ukrainian weekday label: 'Пн', 'Вт', ..."""
    return _weekdays_short()[value.weekday()]


def range_label(start: date, end: date, *, include_month: bool = True) -> str:
    """Human date range: '14–20 грудня' or a compact '14–20' for chart axes."""
    if start == end:
        if include_month:
            return msg(
                "stats_digest.period.fragment_single",
                start_day=start.day,
                month=_month_name_genitive(start.month),
            )
        return msg("stats_digest.period.fragment_single_short", start_day=start.day)
    if start.month == end.month and start.year == end.year:
        if include_month:
            return msg(
                "stats_digest.period.fragment",
                start_day=start.day,
                end_day=end.day,
                month=_month_name_genitive(start.month),
            )
        return msg(
            "stats_digest.period.fragment_short",
            start_day=start.day,
            end_day=end.day,
        )
    if start.year == end.year:
        return msg(
            "stats_digest.period.fragment_cross_month",
            start_day=start.day,
            start_month=_month_name_genitive(start.month),
            end_day=end.day,
            end_month=_month_name_genitive(end.month),
        )
    return msg(
        "stats_digest.period.fragment_cross_year",
        start_day=start.day,
        start_month=_month_name_genitive(start.month),
        start_year=start.year,
        end_day=end.day,
        end_month=_month_name_genitive(end.month),
        end_year=end.year,
    )


def period_label(kind: StatsKind, period: str) -> str:
    """Ukrainian period label: '14–20 грудня 2026' / 'грудень 2026'."""
    if kind not in ("weekly", "monthly"):
        raise ValueError(f"unsupported stats digest kind: {kind!r}")
    start, end = period_bounds(kind, period)
    if kind == "monthly":
        return msg(
            "stats_digest.period.monthly",
            month=_months_nominative()[start.month - 1],
            year=start.year,
        )
    if start.year == end.year and start.month == end.month:
        return msg(
            "stats_digest.period.weekly_same_month",
            start_day=start.day,
            end_day=end.day,
            month=_month_name_genitive(start.month),
            year=start.year,
        )
    if start.year == end.year:
        return msg(
            "stats_digest.period.weekly_cross_month",
            start_day=start.day,
            start_month=_month_name_genitive(start.month),
            end_day=end.day,
            end_month=_month_name_genitive(end.month),
            year=start.year,
        )
    return msg(
        "stats_digest.period.weekly_cross_year",
        start_day=start.day,
        start_month=_month_name_genitive(start.month),
        start_year=start.year,
        end_day=end.day,
        end_month=_month_name_genitive(end.month),
        end_year=end.year,
    )


def load_qr_url(design_json: Path | None = None) -> str:
    """Return the app URL from ``design/design.json`` (``qr.url``), or ''."""
    path = design_json or DESIGN_JSON
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, Mapping):
        return ""
    qr = data.get("qr")
    if isinstance(qr, Mapping):
        url = qr.get("url")
        if isinstance(url, str) and url.strip():
            return url.strip()
    return ""


# ---------------------------------------------------------------------------
# Validation and normalization
# ---------------------------------------------------------------------------


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{path}: expected an object")
    return value


def _items(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{path}: expected an array")
    return value


def _number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{path}: expected a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{path}: expected a finite number, got {value!r}")
    if number < 0:
        raise ValueError(f"{path}: negative value {value!r}")
    return number


def _integer(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{path}: expected an integer, got {value!r}")
    if value < 0:
        raise ValueError(f"{path}: negative value {value!r}")
    return value


def _iso_date(value: Any, path: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{path}: expected an ISO date, got {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{path}: expected an ISO date, got {value!r}") from None


def _check_complete(kind: StatsKind, period: str, payload: Mapping[str, Any]) -> tuple[date, date]:
    """Fail early on partial periods and non-ok statuses with readable errors."""
    start, end = period_bounds(kind, period)
    status = payload.get("status")
    if status != "ok":
        raise ValueError(f"stats payload {period}: status must be 'ok', got {status!r}")
    period_obj = _mapping(payload.get("period"), "period")
    expected_days = (end - start).days + 1
    covered_days = _integer(period_obj.get("covered_days"), "period.covered_days")
    missing_days = period_obj.get("missing_days")
    if covered_days != expected_days or missing_days != []:
        raise ValueError(
            f"stats period {period} is not complete: covered_days={covered_days}, "
            f"expected_days={expected_days}, missing_days={missing_days!r}"
        )
    return start, end


def _section(payload: Mapping[str, Any], name: str, kind: StatsKind) -> SectionDigestData:
    suffix = "week" if kind == "weekly" else "month"
    section = _mapping(payload.get(name), name)
    unique_houses = _integer(
        section.get(f"unique_houses_{suffix}"), f"{name}.unique_houses_{suffix}"
    )
    events_count = _integer(section.get("events_count"), f"{name}.events_count")
    avg = _number(
        section.get("avg_hours_per_affected_house"), f"{name}.avg_hours_per_affected_house"
    )
    pct = _number(section.get("affected_addresses_pct"), f"{name}.affected_addresses_pct")
    total_hours = _number(section.get("total_house_hours"), f"{name}.total_house_hours")
    peak: date | None = None
    peak_raw = section.get("peak_day")
    if isinstance(peak_raw, Mapping) and peak_raw.get("date") is not None:
        peak = _iso_date(peak_raw.get("date"), f"{name}.peak_day.date")
    settlements: list[SettlementDigestData] = []
    for index, raw in enumerate(_items(section.get("top_settlements"), f"{name}.top_settlements")):
        row = _mapping(raw, f"{name}.top_settlements[{index}]")
        settlement = row.get("settlement")
        if not isinstance(settlement, str) or not settlement.strip():
            raise ValueError(f"{name}.top_settlements[{index}].settlement: expected a name")
        raw_events = row.get("events_count")
        events = (
            _integer(raw_events, f"{name}.top_settlements[{index}].events_count")
            if raw_events is not None
            else 0
        )
        settlements.append(
            SettlementDigestData(
                settlement=settlement.strip(),
                total_house_hours=_number(
                    row.get("total_house_hours"),
                    f"{name}.top_settlements[{index}].total_house_hours",
                ),
                events_count=events,
            )
        )
    raw_affected_settlements = section.get("affected_settlements")
    affected_settlements = (
        _integer(raw_affected_settlements, f"{name}.affected_settlements")
        if raw_affected_settlements is not None
        else len(settlements)
    )
    settlements.sort(key=lambda item: item.total_house_hours, reverse=True)
    return SectionDigestData(
        avg_hours_per_house=avg,
        events_count=events_count,
        unique_houses=unique_houses,
        affected_pct=pct,
        total_house_hours=total_hours,
        peak_day=peak,
        top_settlements=tuple(settlements),
        affected_settlements=affected_settlements,
    )


def _okrugs(combined: Mapping[str, Any]) -> tuple[OkrugDigestData, ...]:
    rows = _items(combined.get("by_okruh"), "combined.by_okruh")
    okrugs: list[OkrugDigestData] = []
    for index, raw in enumerate(rows):
        row = _mapping(raw, f"combined.by_okruh[{index}]")
        name = row.get("okruh_name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"combined.by_okruh[{index}].okruh_name: expected a name")
        raw_id = row.get("okruh_id")
        okrug_id = raw_id.strip() if isinstance(raw_id, str) else ""
        okrugs.append(
            OkrugDigestData(
                name=name.strip(),
                avg_hours_per_house=_number(
                    row.get("avg_hours_per_house"),
                    f"combined.by_okruh[{index}].avg_hours_per_house",
                ),
                affected_houses=_integer(
                    row.get("affected_houses"), f"combined.by_okruh[{index}].affected_houses"
                ),
                total_houses=_integer(
                    row.get("total_houses"), f"combined.by_okruh[{index}].total_houses"
                ),
                affected_pct=_number(
                    row.get("affected_addresses_pct"),
                    f"combined.by_okruh[{index}].affected_addresses_pct",
                ),
                okrug_id=okrug_id,
            )
        )
    okrugs.sort(key=lambda item: (-item.avg_hours_per_house, -item.total_houses, item.name))
    return tuple(okrugs)


def _extract_subqueue_hours(raw: Any, path: str) -> dict[str, float] | None:
    if raw is None:
        return None
    mapping = _mapping(raw, path)
    result: dict[str, float] = {}
    for sq in SUBQUEUE_ORDER:
        if sq in mapping and mapping[sq] is not None:
            result[sq] = _number(mapping[sq], f"{path}[{sq}]")
    return result or None


def _extract_subqueue_houses(raw: Any, path: str) -> dict[str, int] | None:
    if raw is None:
        return None
    mapping = _mapping(raw, path)
    result: dict[str, int] = {}
    for sq in SUBQUEUE_ORDER:
        if sq in mapping and mapping[sq] is not None:
            result[sq] = _integer(mapping[sq], f"{path}[{sq}]")
    return result or None


def _weekly_gpv_days(
    gpv: Mapping[str, Any], start: date, end: date
) -> tuple[GpvDayDigestData, ...]:
    rows = _items(gpv.get("days"), "gpv.days")
    days: list[GpvDayDigestData] = []
    for index, raw in enumerate(rows):
        row = _mapping(raw, f"gpv.days[{index}]")
        day = _iso_date(row.get("date"), f"gpv.days[{index}].date")
        value_raw = row.get("avg_outage_hours")
        if value_raw is None or row.get("data_available") is not True:
            value: float | None = None
            day_matrix: dict[str, float] | None = None
        else:
            value = _number(value_raw, f"gpv.days[{index}].avg_outage_hours")
            # Optional data_contract 1.3 field: always read via .get(...).
            day_matrix = _extract_subqueue_hours(
                row.get("hours_by_subqueue"),
                f"gpv.days[{index}].hours_by_subqueue",
            )
        days.append(GpvDayDigestData(day=day, avg_outage_hours=value, hours_by_subqueue=day_matrix))
    expected = [(start + timedelta(days=offset)) for offset in range((end - start).days + 1)]
    if [item.day for item in days] != expected:
        raise ValueError(
            f"weekly digest requires {len(expected)} GPV day bars "
            f"for {start.isoformat()}..{end.isoformat()}, got {len(days)}"
        )
    return tuple(days)


def _monthly_week_bars(
    payload: Mapping[str, Any], start: date, end: date, expected_days: int
) -> tuple[WeekDigestData, ...]:
    rows = _items(payload.get("weeks"), "weeks")
    if not 4 <= len(rows) <= 6:
        raise ValueError(f"monthly digest requires 4..6 week fragments, got {len(rows)}")
    bars: list[WeekDigestData] = []
    cursor = start
    covered_sum = 0
    expected_sum = 0
    for index, raw in enumerate(rows):
        row = _mapping(raw, f"weeks[{index}]")
        frag_start = _iso_date(row.get("from"), f"weeks[{index}].from")
        frag_end = _iso_date(row.get("to"), f"weeks[{index}].to")
        expected = _integer(row.get("expected_days"), f"weeks[{index}].expected_days")
        covered = _integer(row.get("covered_days"), f"weeks[{index}].covered_days")
        actual = (frag_end - frag_start).days + 1
        if frag_start != cursor or frag_end < frag_start or expected != actual:
            raise ValueError(f"weeks[{index}]: fragment {frag_start}..{frag_end} breaks the month")
        if covered != expected or row.get("coverage") not in ("complete", "partial"):
            raise ValueError(f"weeks[{index}]: month fragment is not complete")
        if frag_end > end:
            raise ValueError(f"weeks[{index}]: fragment ends after the month")
        value = _number(
            row.get("combined_avg_daily_hours_per_affected_house"),
            f"weeks[{index}].combined_avg_daily_hours_per_affected_house",
        )
        raw_gpv = row.get("gpv_avg_daily_outage_hours")
        gpv_value = (
            _number(raw_gpv, f"weeks[{index}].gpv_avg_daily_outage_hours")
            if raw_gpv is not None
            else None
        )
        bars.append(
            WeekDigestData(
                start=frag_start,
                end=frag_end,
                days=expected,
                avg_daily_hours=value,
                gpv_avg_daily_hours=gpv_value,
            )
        )
        cursor = frag_end + timedelta(days=1)
        covered_sum += covered
        expected_sum += expected
    if cursor != end + timedelta(days=1) or expected_sum != expected_days:
        raise ValueError("weeks: fragments do not cover the full calendar month")
    if covered_sum != expected_days:
        raise ValueError("weeks: covered_days sum does not match the full month")
    return tuple(bars)


def _monthly_gpv_days(gpv: Mapping[str, Any]) -> tuple[GpvDayDigestData, ...]:
    days: list[GpvDayDigestData] = []
    raw_days = gpv.get("days")
    if raw_days is None:
        return ()
    for index, raw in enumerate(_items(raw_days, "gpv.days")):
        row = _mapping(raw, f"gpv.days[{index}]")
        value_raw = row.get("avg_outage_hours")
        if value_raw is None or row.get("data_available") is not True:
            continue
        day = _iso_date(row.get("date"), f"gpv.days[{index}].date")
        day_matrix = _extract_subqueue_hours(
            row.get("hours_by_subqueue"),
            f"gpv.days[{index}].hours_by_subqueue",
        )
        days.append(
            GpvDayDigestData(
                day=day,
                avg_outage_hours=_number(value_raw, f"gpv.days[{index}].avg_outage_hours"),
                hours_by_subqueue=day_matrix,
            )
        )
    return tuple(days)


def monthly_gpv_week_matrix(data: DigestData) -> tuple[dict[str, float | None], ...]:
    """Average daily GPV outage hours per subqueue across each month week fragment."""
    matrix: list[dict[str, float | None]] = []
    for week in data.week_bars:
        matching = [
            day_item
            for day_item in data.gpv_days
            if week.start <= day_item.day <= week.end and day_item.hours_by_subqueue is not None
        ]
        col: dict[str, float | None] = {}
        for sq in SUBQUEUE_ORDER:
            vals = [
                day_item.hours_by_subqueue[sq]
                for day_item in matching
                if day_item.hours_by_subqueue is not None and sq in day_item.hours_by_subqueue
            ]
            col[sq] = round(sum(vals) / len(vals), 1) if vals else None
        matrix.append(col)
    return tuple(matrix)


def _peak(
    days: tuple[GpvDayDigestData, ...],
) -> tuple[date | None, float | None]:
    best: tuple[date, float] | None = None
    for item in days:
        if item.avg_outage_hours is None:
            continue
        if best is None or item.avg_outage_hours > best[1]:
            best = (item.day, item.avg_outage_hours)
    if best is None:
        return None, None
    return best


def extract_digest_data(kind: StatsKind, period: str, payload: Mapping[str, Any]) -> DigestData:
    """Validate a stats payload and return its normalized digest view.

    Raises :class:`ValueError` when the payload is partial (status is not
    ``ok`` or coverage is incomplete), fails the publisher quality gate, or
    lacks the structural fields required to build texts and the card.
    """
    if kind not in ("weekly", "monthly"):
        raise ValueError(f"unsupported stats digest kind: {kind!r}")
    if not isinstance(payload, Mapping):
        raise ValueError("stats payload: expected an object")
    start, end = _check_complete(kind, period, payload)
    reasons = validate_stats_payload(kind, period, dict(payload))
    if reasons:
        raise ValueError(f"stats payload {period} is not publishable: " + "; ".join(reasons))
    expected_days = (end - start).days + 1
    combined = _mapping(payload.get("combined"), "combined")
    suffix = "week" if kind == "weekly" else "month"
    affected = _integer(
        combined.get(f"affected_houses_{suffix}"), f"combined.affected_houses_{suffix}"
    )
    total_registry = _integer(
        combined.get("total_registry_houses"), "combined.total_registry_houses"
    )
    avg_hours = _number(
        combined.get("avg_hours_per_affected_house"), "combined.avg_hours_per_affected_house"
    )
    total_hours = _number(combined.get("total_house_hours"), "combined.total_house_hours")
    pct = _number(combined.get("affected_addresses_pct"), "combined.affected_addresses_pct")
    overlap = _number(combined.get("overlap_house_hours"), "combined.overlap_house_hours")
    if kind == "monthly":
        avg_daily = _number(
            combined.get("avg_daily_hours_per_affected_house"),
            "combined.avg_daily_hours_per_affected_house",
        )
    else:
        avg_daily = avg_hours / expected_days if expected_days else 0.0

    emergency = _section(payload, "emergency", kind)
    planned = _section(payload, "planned", kind)
    gpv = _mapping(payload.get("gpv"), "gpv")
    gpv_avg_daily = _number(gpv.get("avg_daily_outage_hours"), "gpv.avg_daily_outage_hours")
    gpv_covered = _integer(gpv.get("covered_days"), "gpv.covered_days")
    gpv_total_by_sq = _extract_subqueue_hours(
        gpv.get("total_hours_by_subqueue"), "gpv.total_hours_by_subqueue"
    )
    # Optional data_contract 1.3 field: always read via .get(...).
    gpv_houses_by_sq = _extract_subqueue_houses(
        gpv.get("houses_by_subqueue"), "gpv.houses_by_subqueue"
    )
    raw_gpv_avg_house = gpv.get("avg_hours_per_affected_house")
    gpv_avg_house = (
        _number(raw_gpv_avg_house, "gpv.avg_hours_per_affected_house")
        if raw_gpv_avg_house is not None
        else None
    )
    raw_gpv_affected = gpv.get(f"affected_houses_{suffix}")
    gpv_affected = (
        _integer(raw_gpv_affected, f"gpv.affected_houses_{suffix}")
        if raw_gpv_affected is not None
        else None
    )
    okrugs = _okrugs(combined)

    if kind == "weekly":
        gpv_days = _weekly_gpv_days(gpv, start, end)
        week_bars: tuple[WeekDigestData, ...] = ()
        peak_day, peak_hours = _peak(gpv_days)
        heaviest_week: WeekDigestData | None = None
    else:
        week_bars = _monthly_week_bars(payload, start, end, expected_days)
        gpv_days = _monthly_gpv_days(gpv)
        peak_day, peak_hours = _peak(gpv_days)
        heaviest_week = max(week_bars, key=lambda item: item.avg_daily_hours)
    return DigestData(
        kind=kind,
        period=period,
        period_start=start,
        period_end=end,
        covered_days=expected_days,
        expected_days=expected_days,
        avg_hours_per_house=avg_hours,
        avg_daily_hours=avg_daily,
        total_house_hours=total_hours,
        total_registry_houses=total_registry,
        affected_houses=affected,
        affected_pct=pct,
        overlap_house_hours=overlap,
        emergency=emergency,
        planned=planned,
        gpv_avg_daily_hours=gpv_avg_daily,
        gpv_covered_days=gpv_covered,
        gpv_days=gpv_days,
        week_bars=week_bars,
        okrugs=okrugs,
        gpv_peak_day=peak_day,
        gpv_peak_hours=peak_hours,
        heaviest_week=heaviest_week,
        gpv_total_hours_by_subqueue=gpv_total_by_sq,
        gpv_houses_by_subqueue=gpv_houses_by_sq,
        gpv_avg_hours_per_house=gpv_avg_house,
        gpv_affected_houses=gpv_affected,
    )


# ---------------------------------------------------------------------------
# Text builders
# ---------------------------------------------------------------------------


def _title(data: DigestData) -> str:
    period = period_label(data.kind, data.period)
    if data.kind == "weekly":
        return msg("stats_digest.title.weekly", period=period)
    return msg("stats_digest.title.monthly", period=period)


def _headline_period(data: DigestData) -> str:
    label = period_label(data.kind, data.period)
    if data.kind == "monthly":
        return label[:1].upper() + label[1:]
    return label


def _day_or_dash(value: date | None) -> str:
    return day_month_label(value) if value is not None else msg("stats_digest.day.none")


def _peak_text(data: DigestData) -> str:
    if data.gpv_peak_day is not None and data.gpv_peak_hours is not None:
        return msg(
            "stats_digest.peak.day",
            day=day_month_label(data.gpv_peak_day),
            value=format_decimal(data.gpv_peak_hours),
        )
    return msg("stats_digest.peak.none")


def _telegram_caption(data: DigestData) -> str:
    avg_daily = format_decimal(data.avg_daily_hours)
    avg_total = format_decimal(data.avg_hours_per_house)
    affected = format_int(data.affected_houses)
    total = format_int(data.total_registry_houses)
    pct = format_pct(data.affected_pct)
    lines: list[str] = [
        msg("stats_digest.telegram.headline", period=_headline_period(data), avg_daily=avg_daily),
    ]
    if data.kind == "weekly":
        lines.append(msg("stats_digest.telegram.lead_weekly"))
        lines.append(
            msg(
                "stats_digest.telegram.total_weekly",
                avg_total=avg_total,
                affected=affected,
                total=total,
                pct=pct,
            )
        )
        lines.append(
            msg(
                "stats_digest.telegram.gpv_weekly",
                gpv_daily=format_decimal(data.gpv_avg_daily_hours),
                peak=_peak_text(data),
            )
        )
    else:
        lines.append(msg("stats_digest.telegram.lead_monthly"))
        lines.append(
            msg(
                "stats_digest.telegram.total_monthly",
                avg_total=avg_total,
                affected=affected,
                total=total,
                pct=pct,
            )
        )
        week = data.heaviest_week
        week_range = range_label(week.start, week.end) if week is not None else ""
        week_value = format_decimal(week.avg_daily_hours) if week is not None else ""
        lines.append(
            msg(
                "stats_digest.telegram.gpv_monthly",
                gpv_daily=format_decimal(data.gpv_avg_daily_hours),
                peak=_peak_text(data),
                week_range=week_range,
                week_value=week_value,
            )
        )
    lines.append(
        msg(
            "stats_digest.telegram.emergency",
            events=plural_events(data.emergency.events_count),
            houses=plural_houses(data.emergency.unique_houses),
            pct=format_pct(data.emergency.affected_pct),
            avg=format_decimal(data.emergency.avg_hours_per_house),
            peak=_day_or_dash(data.emergency.peak_day),
        )
    )
    lines.append(
        msg(
            "stats_digest.telegram.planned",
            events=plural_events(data.planned.events_count),
            houses=plural_houses(data.planned.unique_houses),
            pct=format_pct(data.planned.affected_pct),
            avg=format_decimal(data.planned.avg_hours_per_house),
            peak=_day_or_dash(data.planned.peak_day),
        )
    )
    if data.okrugs:
        top = data.okrugs[0]
        lines.append(
            msg(
                "stats_digest.telegram.top_okrug",
                okrug=top.name,
                avg=format_decimal(top.avg_hours_per_house),
            )
        )
    lines.append("")
    lines.append(msg("stats_digest.telegram.footer"))
    url = load_qr_url()
    if url:
        lines.append(msg("stats_digest.telegram.link", url=url))
    return "\n".join(lines)


def _settlement_items(items: tuple[SettlementDigestData, ...], limit: int = 5) -> str:
    return "; ".join(
        msg(
            "stats_digest.facebook.settlement_item",
            name=item.settlement,
            hours=format_decimal(item.total_house_hours),
        )
        for item in items[:limit]
    )


def _facebook_text(data: DigestData) -> str:
    avg_daily = format_decimal(data.avg_daily_hours)
    avg_total = format_decimal(data.avg_hours_per_house)
    affected = format_int(data.affected_houses)
    total = format_int(data.total_registry_houses)
    pct = format_pct(data.affected_pct)
    lines: list[str] = [_title(data), ""]
    if data.kind == "weekly":
        lines.append(msg("stats_digest.facebook.lead", avg_daily=avg_daily))
        lines.append(
            msg(
                "stats_digest.facebook.totals_weekly",
                avg_total=avg_total,
                affected=affected,
                total=total,
                pct=pct,
            )
        )
    else:
        lines.append(msg("stats_digest.facebook.lead", avg_daily=avg_daily))
        lines.append(
            msg(
                "stats_digest.facebook.totals_monthly",
                avg_total=avg_total,
                affected=affected,
                total=total,
                pct=pct,
            )
        )
    lines.append("")
    lines.append(msg("stats_digest.facebook.section_title"))
    if data.kind == "weekly":
        lines.append(
            msg(
                "stats_digest.facebook.gpv_weekly",
                gpv_daily=format_decimal(data.gpv_avg_daily_hours),
                peak=_peak_text(data),
            )
        )
    else:
        lines.append(
            msg(
                "stats_digest.facebook.gpv_monthly",
                gpv_daily=format_decimal(data.gpv_avg_daily_hours),
                peak=_peak_text(data),
            )
        )
    lines.append(
        msg(
            "stats_digest.facebook.emergency",
            events=plural_events(data.emergency.events_count),
            houses=plural_houses(data.emergency.unique_houses),
            pct=format_pct(data.emergency.affected_pct),
            avg=format_decimal(data.emergency.avg_hours_per_house),
            peak=_day_or_dash(data.emergency.peak_day),
        )
    )
    lines.append(
        msg(
            "stats_digest.facebook.planned",
            events=plural_events(data.planned.events_count),
            houses=plural_houses(data.planned.unique_houses),
            pct=format_pct(data.planned.affected_pct),
            avg=format_decimal(data.planned.avg_hours_per_house),
            peak=_day_or_dash(data.planned.peak_day),
        )
    )
    if data.week_bars:
        lines.append("")
        lines.append(msg("stats_digest.facebook.weeks_title"))
        for week in data.week_bars:
            gpv_part = (
                format_decimal(week.gpv_avg_daily_hours)
                if week.gpv_avg_daily_hours is not None
                else msg("stats_digest.day.none")
            )
            lines.append(
                msg(
                    "stats_digest.facebook.weeks_line",
                    range=range_label(week.start, week.end),
                    days=plural_days(week.days),
                    value=format_decimal(week.avg_daily_hours),
                    gpv_value=gpv_part,
                )
            )
    if data.okrugs:
        lines.append("")
        lines.append(msg("stats_digest.facebook.okrugs_title"))
        for index, okrug in enumerate(data.okrugs[:3], start=1):
            lines.append(
                msg(
                    "stats_digest.facebook.okrug_line",
                    index=index,
                    name=okrug.name,
                    avg=format_decimal(okrug.avg_hours_per_house),
                )
            )
    if data.emergency.top_settlements or data.planned.top_settlements:
        lines.append("")
        lines.append(msg("stats_digest.facebook.settlements_title"))
        if data.emergency.top_settlements:
            lines.append(
                msg(
                    "stats_digest.facebook.settlements_emergency",
                    items=_settlement_items(data.emergency.top_settlements),
                )
            )
        if data.planned.top_settlements:
            lines.append(
                msg(
                    "stats_digest.facebook.settlements_planned",
                    items=_settlement_items(data.planned.top_settlements),
                )
            )
    lines.append("")
    lines.append(msg("stats_digest.facebook.methodology_title"))
    lines.append(
        msg(
            "stats_digest.facebook.methodology_combined",
            overlap=format_decimal(data.overlap_house_hours),
        )
    )
    lines.append(
        msg(
            "stats_digest.facebook.methodology_gpv",
            covered=data.gpv_covered_days,
            expected=data.expected_days,
        )
    )
    lines.append(msg("stats_digest.facebook.methodology_categories", total=total))
    if data.kind == "monthly":
        lines.append(msg("stats_digest.facebook.methodology_monthly"))
    lines.append("")
    lines.append(
        msg(
            "stats_digest.facebook.footer",
            covered=data.covered_days,
            expected=data.expected_days,
        )
    )
    url = load_qr_url()
    if url:
        lines.append(msg("stats_digest.facebook.link", url=url))
    return "\n".join(lines)


def _join_uk(items: list[str]) -> str:
    if len(items) <= 1:
        return items[0] if items else ""
    conj = msg("stats_digest.conjunction")
    if len(items) == 2:
        return f"{items[0]}{conj}{items[1]}"
    return ", ".join(items[:-1]) + f"{conj}{items[-1]}"


def _series_namespace(kind: StatsKind) -> str:
    return "weekly_series" if kind == "weekly" else "monthly_series"


def _series_summary_caption(data: DigestData, period: str) -> str:
    base = f"stats_digest.telegram.{_series_namespace(data.kind)}.summary"
    headline_period = _headline_period(data) if data.kind == "monthly" else period
    lines = [msg(f"{base}.headline", period=headline_period), ""]
    is_zero = (
        data.avg_hours_per_house == 0
        and data.emergency.events_count == 0
        and data.planned.events_count == 0
        and data.gpv_avg_daily_hours == 0
    )
    if is_zero:
        if data.kind == "monthly":
            lines.append(
                msg(f"{base}.lead_zero", period=period, days=plural_days(data.expected_days))
            )
        else:
            lines.append(msg(f"{base}.lead_zero", period=period))
    else:
        off_pct = min(100, max(0, round(data.avg_daily_hours / 24.0 * 100.0)))
        light_pct = 100 - off_pct
        if data.kind == "monthly":
            lines.append(
                msg(
                    f"{base}.lead",
                    avg_daily=format_duration_uk(data.avg_daily_hours),
                    avg_period=format_duration_uk(data.avg_hours_per_house),
                    light_pct=light_pct,
                )
            )
        else:
            lines.append(
                msg(
                    f"{base}.lead",
                    avg_daily=format_duration_uk(data.avg_daily_hours),
                    avg_week=format_duration_uk(data.avg_hours_per_house),
                    light_pct=light_pct,
                )
            )
    lines.extend(
        [
            "",
            msg(f"{base}.note"),
            "",
            msg(f"{base}.next_intro"),
            msg(f"{base}.next_2"),
            msg(f"{base}.next_3"),
            msg(f"{base}.next_4"),
        ]
    )
    return "\n".join(lines)


def _series_gpv_parts(data: DigestData, period: str) -> tuple[str, str | None]:
    base = f"stats_digest.telegram.{_series_namespace(data.kind)}.gpv"
    headline_period = _headline_period(data) if data.kind == "monthly" else period
    headline = msg(f"{base}.headline", period=headline_period)
    totals = data.gpv_total_hours_by_subqueue or {}
    is_zero = data.gpv_avg_daily_hours == 0 and all(value == 0 for value in totals.values())
    if is_zero:
        zero_lead = msg(f"{base}.lead_zero", period=period)
        zero_quote = f"<blockquote>{msg(f'{base}.disclaimer')}</blockquote>"
        return "\n".join([headline, "", zero_lead, "", zero_quote]), None

    lead = (
        msg(f"{base}.lead", total_hours=data.expected_days * 24)
        if data.kind == "monthly"
        else msg(f"{base}.lead")
    )
    detail_lines: list[str] = []
    gpv_houses = data.gpv_affected_houses
    total_houses = (
        gpv_houses if gpv_houses is not None and gpv_houses > 0 else data.total_registry_houses
    )
    if data.gpv_avg_hours_per_house is not None:
        gpv_period_hours = data.gpv_avg_hours_per_house
        gpv_daily_hours = gpv_period_hours / data.expected_days if data.expected_days else 0.0
    else:
        gpv_daily_hours = data.gpv_avg_daily_hours
        gpv_period_hours = gpv_daily_hours * data.expected_days
    if data.kind == "monthly":
        detail_lines.append(
            msg(
                f"{base}.addresses",
                total_houses=plural_houses(total_houses),
                gpv_daily=format_duration_uk(gpv_daily_hours),
                gpv_period=format_duration_uk(gpv_period_hours),
            )
        )
    else:
        detail_lines.append(
            msg(
                f"{base}.addresses",
                total_houses=plural_houses(total_houses),
                gpv_daily=format_duration_uk(gpv_daily_hours),
                gpv_week=format_duration_uk(gpv_period_hours),
            )
        )

    houses_by_sq = data.gpv_houses_by_subqueue
    sq_values = [(sq, totals[sq]) for sq in SUBQUEUE_ORDER if sq in totals]
    if sq_values:
        min_hours = min(val for _, val in sq_values)
        max_hours = max(val for _, val in sq_values)
        min_sqs = [sq for sq, val in sq_values if val == min_hours]
        max_sqs = [sq for sq, val in sq_values if val == max_hours]

        def _houses_label(sqs: list[str]) -> str | None:
            if houses_by_sq is None:
                return None
            if not all(sq in houses_by_sq for sq in sqs):
                return None
            if len(sqs) == 1:
                return plural_houses(houses_by_sq[sqs[0]])
            return (
                _join_uk([format_int(houses_by_sq[sq]) for sq in sqs])
                + " "
                + plural_word("houses", houses_by_sq[sqs[-1]])
            )

        min_h_label = _houses_label(min_sqs)
        min_suffix = msg(f"{base}.houses_paren", houses=min_h_label) if min_h_label else ""
        if len(min_sqs) == 1:
            detail_lines.append(
                msg(
                    f"{base}.min_single",
                    subqueue=min_sqs[0],
                    hours=format_duration_uk(min_hours),
                    houses_suffix=min_suffix,
                )
            )
        else:
            detail_lines.append(
                msg(
                    f"{base}.min_tie",
                    subqueues=_join_uk(min_sqs),
                    hours=format_duration_uk(min_hours),
                    houses_suffix=min_suffix,
                )
            )

        max_h_label = _houses_label(max_sqs)
        diff = max_hours - min_hours
        if max_h_label and diff > 0:
            meta_suffix = msg(
                f"{base}.houses_diff_paren",
                houses=max_h_label,
                diff=format_duration_uk(diff),
            )
        elif max_h_label:
            meta_suffix = msg(f"{base}.houses_paren", houses=max_h_label)
        elif diff > 0:
            meta_suffix = msg(f"{base}.diff_only_paren", diff=format_duration_uk(diff))
        else:
            meta_suffix = ""
        if len(max_sqs) == 1:
            detail_lines.append(
                msg(
                    f"{base}.max_single",
                    subqueue=max_sqs[0],
                    hours=format_duration_uk(max_hours),
                    meta_suffix=meta_suffix,
                )
            )
        else:
            detail_lines.append(
                msg(
                    f"{base}.max_tie",
                    subqueues=_join_uk(max_sqs),
                    hours=format_duration_uk(max_hours),
                    meta_suffix=meta_suffix,
                )
            )

    if data.gpv_peak_day is not None:
        peak_day_data = next(
            (item for item in data.gpv_days if item.day == data.gpv_peak_day),
            None,
        )
        peak_label = day_month_label(data.gpv_peak_day)
        if peak_day_data is not None and peak_day_data.hours_by_subqueue:
            p_vals = list(peak_day_data.hours_by_subqueue.values())
            p_min, p_max = min(p_vals), max(p_vals)
            if p_min == p_max:
                detail_lines.append(
                    msg(
                        f"{base}.peak_equal",
                        day=peak_label,
                        hours=format_duration_uk(p_max),
                    )
                )
            else:
                detail_lines.append(
                    msg(
                        f"{base}.peak_range",
                        day=peak_label,
                        min_h=format_compact_hours(p_min),
                        max_h=format_compact_hours(p_max),
                    )
                )
        elif data.gpv_peak_hours is not None:
            detail_lines.append(
                msg(
                    f"{base}.peak_avg",
                    day=peak_label,
                    avg=format_duration_uk(data.gpv_peak_hours),
                )
            )

    if data.kind == "monthly" and data.heaviest_week is not None:
        detail_lines.append(
            msg(
                f"{base}.heaviest_week",
                range=range_label(data.heaviest_week.start, data.heaviest_week.end),
                avg=format_duration_uk(data.heaviest_week.avg_daily_hours),
            )
        )

    notes = [msg(f"{base}.disclaimer")]
    if (
        houses_by_sq is not None
        and data.total_registry_houses > 0
        and sum(houses_by_sq.values()) > data.total_registry_houses
    ):
        notes.append(
            msg(
                f"{base}.multi_subqueue_note",
                subqueues_sum=format_int(sum(houses_by_sq.values())),
                total=format_int(data.total_registry_houses),
            )
        )
    quote_line = f"<blockquote>{' '.join(notes)}</blockquote>"
    full_caption = "\n".join([headline, "", lead, "", *detail_lines, "", quote_line])
    if visible_len(full_caption) <= TELEGRAM_CAPTION_LIMIT:
        return full_caption, None
    # Overflow: keep the full details verbatim in a silent follow-up text post.
    short_caption = "\n".join([headline, "", lead])
    followup_text = "\n".join([*detail_lines, "", quote_line])
    return short_caption, followup_text


def _series_outages_caption(data: DigestData, period: str) -> str:
    base = f"stats_digest.telegram.{_series_namespace(data.kind)}.outages"
    headline_period = _headline_period(data) if data.kind == "monthly" else period
    lines = [msg(f"{base}.headline", period=headline_period), ""]
    for section, top_key, zero_key in (
        (data.emergency, f"{base}.emergency_top", f"{base}.emergency_zero"),
        (data.planned, f"{base}.planned_top", f"{base}.planned_zero"),
    ):
        if section.events_count == 0 or not section.top_settlements:
            lines.append(msg(zero_key))
            continue
        top = section.top_settlements[:4]
        items = ", ".join(
            msg(
                f"{base}.settlement_item",
                name=item.settlement,
                events=plural_events(item.events_count),
            )
            for item in top
        )
        lines.append(msg(top_key, count=len(top), items=items))
    if data.emergency.events_count > 0 or data.planned.events_count > 0:
        lines.extend(["", msg(f"{base}.note")])
    return "\n".join(lines)


def _series_okrugs_caption(data: DigestData, period: str) -> str:
    base = f"stats_digest.telegram.{_series_namespace(data.kind)}.okrugs"
    headline_period = _headline_period(data) if data.kind == "monthly" else period
    lines = [msg(f"{base}.headline", period=headline_period), ""]
    if not data.okrugs or all(item.avg_hours_per_house == 0 for item in data.okrugs):
        lines.append(msg(f"{base}.lead_zero", period=period))
        return "\n".join(lines)

    city = next(
        (item for item in data.okrugs if item.okrug_id == "city_center"),
        None,
    )
    starostyn = [item for item in data.okrugs if item.okrug_id != "city_center"]
    top_starostyn = starostyn[:3]
    show_city = city is not None
    lightest_starostyn = (
        min(
            starostyn,
            key=lambda item: (item.avg_hours_per_house, item.total_houses, item.name),
        )
        if starostyn
        else None
    )
    show_lightest = lightest_starostyn is not None and (
        len(starostyn) > 3 or lightest_starostyn not in top_starostyn
    )
    overall_lightest = min(
        data.okrugs,
        key=lambda item: (item.avg_hours_per_house, item.total_houses, item.name),
    )

    if show_city and show_lightest:
        lines.append(msg(f"{base}.lead"))
    elif show_lightest:
        lines.append(msg(f"{base}.lead_city_in_top"))
    else:
        lines.append(msg(f"{base}.lead_minimal"))

    if show_city or show_lightest:
        lines.append("")
    if show_city and city is not None:
        city_daily = city.avg_hours_per_house / data.expected_days if data.expected_days else 0.0
        lines.append(
            msg(
                f"{base}.city_line",
                name=city.name,
                houses=plural_houses(city.total_houses),
                duration=format_duration_uk(city.avg_hours_per_house),
                daily=format_duration_uk(city_daily),
            )
        )
    if show_lightest and lightest_starostyn is not None:
        target_light = overall_lightest
        diff = data.okrugs[0].avg_hours_per_house - target_light.avg_hours_per_house
        if diff > 0:
            lines.append(
                msg(
                    f"{base}.lightest_line",
                    name=target_light.name,
                    duration=format_duration_uk(target_light.avg_hours_per_house),
                    diff=format_duration_uk(diff),
                )
            )
        else:
            lines.append(
                msg(
                    f"{base}.lightest_line_equal",
                    name=target_light.name,
                    duration=format_duration_uk(target_light.avg_hours_per_house),
                )
            )
    return "\n".join(lines)


def _build_series_telegram_posts(data: DigestData) -> tuple[WeeklyTelegramPostText, ...]:
    period = period_label(data.kind, data.period)
    gpv_caption, gpv_followup = _series_gpv_parts(data, period)
    raw: tuple[tuple[str, str, str | None], ...] = (
        ("summary", _series_summary_caption(data, period), None),
        ("gpv", gpv_caption, gpv_followup),
        ("outages", _series_outages_caption(data, period), None),
        ("okrugs", _series_okrugs_caption(data, period), None),
    )
    posts: list[WeeklyTelegramPostText] = []
    for slot, caption, followup in raw:
        length = visible_len(caption)
        if length > TELEGRAM_CAPTION_LIMIT:
            raise ValueError(
                f"Telegram caption for {data.kind} {data.period} slot {slot!r} is too long: "
                f"{length} > {TELEGRAM_CAPTION_LIMIT} visible characters"
            )
        if followup is not None:
            followup_len = visible_len(followup)
            if followup_len > TELEGRAM_TEXT_LIMIT:
                raise ValueError(
                    f"Telegram follow-up for {data.kind} {data.period} slot {slot!r} is too long: "
                    f"{followup_len} > {TELEGRAM_TEXT_LIMIT} visible characters"
                )
        posts.append(WeeklyTelegramPostText(slot=slot, caption=caption, followup_text=followup))
    return tuple(posts)


def _facebook_series_text(data: DigestData) -> str:
    """Build the unified plain-text Facebook post for the 4-square carousel."""
    period = period_label(data.kind, data.period)
    ns = _series_namespace(data.kind)
    base = f"stats_digest.facebook.{ns}"
    tg_gpv = f"stats_digest.telegram.{ns}.gpv"
    lines = [
        msg(f"{base}.headline", period=period),
        msg(f"{base}.community"),
        "",
    ]
    totals = data.gpv_total_hours_by_subqueue or {}
    is_zero_all = (
        data.avg_hours_per_house == 0
        and data.emergency.events_count == 0
        and data.planned.events_count == 0
        and data.gpv_avg_daily_hours == 0
    )
    if is_zero_all:
        if data.kind == "monthly":
            lines.append(
                msg(f"{base}.lead_zero", period=period, days=plural_days(data.expected_days))
            )
        else:
            lines.append(msg(f"{base}.lead_zero", period=period))
    else:
        off_pct = min(100, max(0, round(data.avg_daily_hours / 24.0 * 100.0)))
        light_pct = 100 - off_pct
        if data.kind == "monthly":
            lines.append(
                msg(
                    f"{base}.lead",
                    avg_daily=format_duration_uk(data.avg_daily_hours),
                    avg_period=format_duration_uk(data.avg_hours_per_house),
                    light_pct=light_pct,
                )
            )
        else:
            lines.append(
                msg(
                    f"{base}.lead",
                    avg_daily=format_duration_uk(data.avg_daily_hours),
                    avg_week=format_duration_uk(data.avg_hours_per_house),
                    light_pct=light_pct,
                )
            )

    # Slide 2: hourly outage schedule (written out in full, never abbreviated).
    lines.extend(["", msg(f"{base}.gpv_title")])
    is_zero_gpv = data.gpv_avg_daily_hours == 0 and all(val == 0 for val in totals.values())
    houses_by_sq = data.gpv_houses_by_subqueue
    if is_zero_gpv:
        lines.append(msg(f"{base}.gpv_zero", period=period))
    else:
        gpv_houses = data.gpv_affected_houses
        total_houses = (
            gpv_houses if gpv_houses is not None and gpv_houses > 0 else data.total_registry_houses
        )
        if data.gpv_avg_hours_per_house is not None:
            gpv_period_hours = data.gpv_avg_hours_per_house
            gpv_daily_hours = gpv_period_hours / data.expected_days if data.expected_days else 0.0
        else:
            gpv_daily_hours = data.gpv_avg_daily_hours
            gpv_period_hours = gpv_daily_hours * data.expected_days
        if data.kind == "monthly":
            lines.append(
                msg(
                    f"{base}.gpv_addresses",
                    total_houses=plural_houses(total_houses),
                    gpv_daily=format_duration_uk(gpv_daily_hours),
                    gpv_period=format_duration_uk(gpv_period_hours),
                )
            )
        else:
            lines.append(
                msg(
                    f"{base}.gpv_addresses",
                    total_houses=plural_houses(total_houses),
                    gpv_daily=format_duration_uk(gpv_daily_hours),
                    gpv_week=format_duration_uk(gpv_period_hours),
                )
            )
        sq_values = [(sq, totals[sq]) for sq in SUBQUEUE_ORDER if sq in totals]
        if sq_values:
            min_hours = min(val for _, val in sq_values)
            max_hours = max(val for _, val in sq_values)
            min_sqs = [sq for sq, val in sq_values if val == min_hours]
            max_sqs = [sq for sq, val in sq_values if val == max_hours]

            def _houses_label(sqs: list[str]) -> str | None:
                if houses_by_sq is None or not all(sq in houses_by_sq for sq in sqs):
                    return None
                if len(sqs) == 1:
                    return plural_houses(houses_by_sq[sqs[0]])
                return (
                    _join_uk([format_int(houses_by_sq[sq]) for sq in sqs])
                    + " "
                    + plural_word("houses", houses_by_sq[sqs[-1]])
                )

            min_h_label = _houses_label(min_sqs)
            min_suffix = msg(f"{tg_gpv}.houses_paren", houses=min_h_label) if min_h_label else ""
            if len(min_sqs) == 1:
                lines.append(
                    msg(
                        f"{base}.gpv_min_single",
                        subqueue=min_sqs[0],
                        hours=format_duration_uk(min_hours),
                        houses_suffix=min_suffix,
                    )
                )
            else:
                lines.append(
                    msg(
                        f"{base}.gpv_min_tie",
                        subqueues=_join_uk(min_sqs),
                        hours=format_duration_uk(min_hours),
                        houses_suffix=min_suffix,
                    )
                )

            max_h_label = _houses_label(max_sqs)
            diff = max_hours - min_hours
            if max_h_label and diff > 0:
                meta_suffix = msg(
                    f"{tg_gpv}.houses_diff_paren",
                    houses=max_h_label,
                    diff=format_duration_uk(diff),
                )
            elif max_h_label:
                meta_suffix = msg(f"{tg_gpv}.houses_paren", houses=max_h_label)
            elif diff > 0:
                meta_suffix = msg(f"{tg_gpv}.diff_only_paren", diff=format_duration_uk(diff))
            else:
                meta_suffix = ""
            if len(max_sqs) == 1:
                lines.append(
                    msg(
                        f"{base}.gpv_max_single",
                        subqueue=max_sqs[0],
                        hours=format_duration_uk(max_hours),
                        meta_suffix=meta_suffix,
                    )
                )
            else:
                lines.append(
                    msg(
                        f"{base}.gpv_max_tie",
                        subqueues=_join_uk(max_sqs),
                        hours=format_duration_uk(max_hours),
                        meta_suffix=meta_suffix,
                    )
                )

        if data.gpv_peak_day is not None:
            peak_day_data = next(
                (item for item in data.gpv_days if item.day == data.gpv_peak_day),
                None,
            )
            peak_label = day_month_label(data.gpv_peak_day)
            if peak_day_data is not None and peak_day_data.hours_by_subqueue:
                p_vals = list(peak_day_data.hours_by_subqueue.values())
                p_min, p_max = min(p_vals), max(p_vals)
                if p_min == p_max:
                    lines.append(
                        msg(
                            f"{base}.gpv_peak_equal",
                            day=peak_label,
                            hours=format_duration_uk(p_max),
                        )
                    )
                else:
                    lines.append(
                        msg(
                            f"{base}.gpv_peak_range",
                            day=peak_label,
                            min_h=format_compact_hours(p_min),
                            max_h=format_compact_hours(p_max),
                        )
                    )
            elif data.gpv_peak_hours is not None:
                lines.append(
                    msg(
                        f"{base}.gpv_peak_avg",
                        day=peak_label,
                        avg=format_duration_uk(data.gpv_peak_hours),
                    )
                )

        if data.kind == "monthly" and data.heaviest_week is not None:
            lines.append(
                msg(
                    f"{base}.gpv_heaviest_week",
                    range=range_label(data.heaviest_week.start, data.heaviest_week.end),
                    avg=format_duration_uk(data.heaviest_week.avg_daily_hours),
                )
            )

    # Slide 3: emergency & planned outages.
    lines.extend(["", msg(f"{base}.outages_title")])
    has_outages = data.emergency.events_count > 0 or data.planned.events_count > 0
    for section, line_key, zero_key in (
        (data.emergency, f"{base}.emergency_line", f"{base}.emergency_zero"),
        (data.planned, f"{base}.planned_line", f"{base}.planned_zero"),
    ):
        if section.events_count == 0:
            lines.append(msg(zero_key))
            continue
        top = section.top_settlements[:4]
        top_suffix = ""
        if top:
            items = ", ".join(
                msg(
                    f"{base}.settlement_item",
                    name=item.settlement,
                    events=plural_events(item.events_count),
                )
                for item in top
            )
            top_suffix = msg(f"{base}.top_settlements_suffix", count=len(top), items=items)
        lines.append(
            msg(
                line_key,
                events=plural_events(section.events_count),
                settlements=plural_settlements(section.affected_settlements),
                houses=plural_houses(section.unique_houses),
                pct=format_pct(section.affected_pct),
                avg=format_duration_uk(section.avg_hours_per_house),
                peak=_day_or_dash(section.peak_day),
                top_suffix=top_suffix,
            )
        )

    # Slide 4: okrugs.
    lines.extend(["", msg(f"{base}.okrugs_title")])
    if not data.okrugs or all(item.avg_hours_per_house == 0 for item in data.okrugs):
        lines.append(msg(f"{base}.okrugs_zero", period=period))
    else:
        city = next((item for item in data.okrugs if item.okrug_id == "city_center"), None)
        starostyn = [item for item in data.okrugs if item.okrug_id != "city_center"]
        top_starostyn = starostyn[:3]
        if city is not None:
            city_daily = (
                city.avg_hours_per_house / data.expected_days if data.expected_days else 0.0
            )
            lines.append(
                msg(
                    f"{base}.okrug_city_line",
                    name=city.name,
                    houses=plural_houses(city.total_houses),
                    duration=format_duration_uk(city.avg_hours_per_house),
                    daily=format_duration_uk(city_daily),
                )
            )
        if top_starostyn:
            top_items = ", ".join(
                msg(
                    f"{base}.okrug_top_item",
                    name=item.name,
                    duration=format_duration_uk(item.avg_hours_per_house),
                )
                for item in top_starostyn
            )
            lines.append(msg(f"{base}.okrug_top_line", items=top_items))
        lightest_starostyn = (
            min(
                starostyn,
                key=lambda item: (item.avg_hours_per_house, item.total_houses, item.name),
            )
            if starostyn
            else None
        )
        show_lightest = lightest_starostyn is not None and (
            len(starostyn) > 3 or lightest_starostyn not in top_starostyn
        )
        if show_lightest:
            overall_lightest = min(
                data.okrugs,
                key=lambda item: (item.avg_hours_per_house, item.total_houses, item.name),
            )
            diff = data.okrugs[0].avg_hours_per_house - overall_lightest.avg_hours_per_house
            if diff > 0:
                lines.append(
                    msg(
                        f"{base}.okrug_lightest_line",
                        name=overall_lightest.name,
                        duration=format_duration_uk(overall_lightest.avg_hours_per_house),
                        diff=format_duration_uk(diff),
                    )
                )
            else:
                lines.append(
                    msg(
                        f"{base}.okrug_lightest_equal",
                        name=overall_lightest.name,
                        duration=format_duration_uk(overall_lightest.avg_hours_per_house),
                    )
                )

    # Methodology & conditional M1 multi-subqueue note.
    note_parts = [
        msg(f"{base}.methodology_note" if has_outages else f"{base}.methodology_note_gpv_only")
    ]
    if (
        not is_zero_gpv
        and houses_by_sq is not None
        and data.total_registry_houses > 0
        and sum(houses_by_sq.values()) > data.total_registry_houses
    ):
        note_parts.append(
            msg(
                f"{base}.gpv_multi_subqueue_note",
                subqueues_sum=format_int(sum(houses_by_sq.values())),
                total=format_int(data.total_registry_houses),
            )
        )
    lines.extend(["", " ".join(note_parts), "", msg(f"{base}.footer")])
    url = load_qr_url()
    if url:
        lines.append(msg("stats_digest.facebook.link", url=url))
    return "\n".join(lines)


def build_facebook_weekly_text(period: str, payload: Mapping[str, Any]) -> str:
    """Build the unified plain-text Facebook post for the 4-square weekly carousel."""
    data = extract_digest_data("weekly", period, payload)
    return _facebook_series_text(data)


def build_facebook_monthly_text(period: str, payload: Mapping[str, Any]) -> str:
    """Build the unified plain-text Facebook post for the 4-square monthly carousel."""
    data = extract_digest_data("monthly", period, payload)
    return _facebook_series_text(data)


def build_digest_title(kind: StatsKind, period: str) -> str:
    """Return the localized digest title without building legacy card texts."""
    label = period_label(kind, period)
    if kind == "weekly":
        return msg("stats_digest.title.weekly", period=label)
    return msg("stats_digest.title.monthly", period=label)


def build_weekly_telegram_posts(
    period: str, payload: Mapping[str, Any]
) -> tuple[WeeklyTelegramPostText, ...]:
    """Build the 4 Telegram HTML captions for the weekly series (Variant C2)."""
    data = extract_digest_data("weekly", period, payload)
    return _build_series_telegram_posts(data)


def build_monthly_telegram_posts(
    period: str, payload: Mapping[str, Any]
) -> tuple[WeeklyTelegramPostText, ...]:
    """Build the 4 Telegram HTML captions for the monthly series."""
    data = extract_digest_data("monthly", period, payload)
    return _build_series_telegram_posts(data)


def build_digest_texts(kind: StatsKind, period: str, payload: Mapping[str, Any]) -> DigestTexts:
    """Build the title, Telegram HTML caption and Facebook text for a digest.

    Raises :class:`ValueError` for partial/invalid payloads and for a caption
    that would exceed the Telegram photo-caption limit (1024 visible chars).
    """
    data = extract_digest_data(kind, period, payload)
    caption = _telegram_caption(data)
    length = visible_len(caption)
    if length > TELEGRAM_CAPTION_LIMIT:
        raise ValueError(
            f"Telegram caption for {kind} {period} is too long: "
            f"{length} > {TELEGRAM_CAPTION_LIMIT} visible characters"
        )
    return DigestTexts(
        title=_title(data),
        telegram_caption=caption,
        facebook_text=_facebook_text(data),
    )
