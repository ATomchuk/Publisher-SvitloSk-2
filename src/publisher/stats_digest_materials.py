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
REPO_ROOT = Path(__file__).resolve().parents[2]
DESIGN_JSON = REPO_ROOT / "design" / "design.json"


@dataclass(frozen=True)
class DigestTexts:
    """Ready-to-publish digest texts (Telegram caption is Telegram HTML)."""

    title: str
    telegram_caption: str
    facebook_text: str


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


@dataclass(frozen=True)
class GpvDayDigestData:
    """One GPV day (weekly bars). ``avg_outage_hours`` is None if unavailable."""

    day: date
    avg_outage_hours: float | None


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
    settlements.sort(key=lambda item: item.total_house_hours, reverse=True)
    return SectionDigestData(
        avg_hours_per_house=avg,
        events_count=events_count,
        unique_houses=unique_houses,
        affected_pct=pct,
        total_house_hours=total_hours,
        peak_day=peak,
        top_settlements=tuple(settlements),
    )


def _okrugs(combined: Mapping[str, Any]) -> tuple[OkrugDigestData, ...]:
    rows = _items(combined.get("by_okruh"), "combined.by_okruh")
    okrugs: list[OkrugDigestData] = []
    for index, raw in enumerate(rows):
        row = _mapping(raw, f"combined.by_okruh[{index}]")
        name = row.get("okruh_name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"combined.by_okruh[{index}].okruh_name: expected a name")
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
            )
        )
    okrugs.sort(key=lambda item: (-item.avg_hours_per_house, -item.total_houses, item.name))
    return tuple(okrugs)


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
        else:
            value = _number(value_raw, f"gpv.days[{index}].avg_outage_hours")
        days.append(GpvDayDigestData(day=day, avg_outage_hours=value))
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
        if covered != expected or row.get("coverage") != "complete":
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
        days.append(
            GpvDayDigestData(
                day=day,
                avg_outage_hours=_number(value_raw, f"gpv.days[{index}].avg_outage_hours"),
            )
        )
    return tuple(days)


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
