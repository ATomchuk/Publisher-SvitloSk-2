"""Period selection and quality gate for statistical digests (plan stages 2.3–2.4).

The gate is deliberately independent from publishing, materials and state:
it answers one question — can this verified stats payload be used for an
automatic weekly/monthly digest?  Source integrity (manifest, schema, SHA) is
handled by :mod:`publisher.stats_source`; this module adds period, coverage
and numeric invariants.

The limits mirror the parser's DST-aware guard: 25 hours per day, 175 hours
per week and 775 hours per month.  They are deliberately not 24/168/744: a
25-hour fall-back day is valid in ``Europe/Kyiv``.
"""

from __future__ import annotations

import calendar
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, TypeGuard

from publisher.stats_source import StatsDatasetResult, StatsKind

MAX_DAILY_HOURS = 25.0
MAX_GPV_DAY_HOURS = 24.0
SUBQUEUE_IDS: tuple[str, ...] = (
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
MAX_PERIOD_HOURS: dict[StatsKind, float] = {
    "weekly": 175.0,
    "monthly": 775.0,
}
WEEK_FRAGMENTS_MIN = 4
WEEK_FRAGMENTS_MAX = 6

_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_WEEK_COVERAGE_VALUES = frozenset({"complete", "partial", "missing"})


@dataclass(frozen=True)
class GateDecision:
    """Structured result of the digest quality gate."""

    passed: bool
    kind: StatsKind
    period: str
    expected_period: str | None
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        """Serialize the decision for a run/digest report."""
        return {
            "passed": self.passed,
            "kind": self.kind,
            "period": self.period,
            "expected_period": self.expected_period,
            "reasons": list(self.reasons),
        }


def expected_weekly_period(on_date: date) -> str:
    """Return the last completed ISO week (Mon–Sun) in ``YYYY-WNN`` form."""
    previous_sunday = on_date - timedelta(days=on_date.weekday() + 1)
    iso = previous_sunday.isocalendar()
    return f"{iso.year:04d}-W{iso.week:02d}"


def expected_monthly_period(on_date: date) -> str:
    """Return the last completed calendar month in ``YYYY-MM`` form."""
    previous_end = on_date.replace(day=1) - timedelta(days=1)
    return f"{previous_end.year:04d}-{previous_end.month:02d}"


def expected_period(kind: StatsKind, on_date: date) -> str:
    """Return the expected completed period for ``kind`` on ``on_date``."""
    if kind == "weekly":
        return expected_weekly_period(on_date)
    return expected_monthly_period(on_date)


def period_bounds(kind: StatsKind, period: str) -> tuple[date, date]:
    """Return inclusive calendar bounds for a validated weekly/monthly id."""
    if kind == "weekly":
        match = _WEEK_RE.fullmatch(period)
        if match is None:
            raise ValueError(f"invalid ISO week id: {period!r}")
        try:
            start = date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
        except ValueError as exc:
            raise ValueError(f"invalid ISO week id: {period!r}") from exc
        return start, start + timedelta(days=6)

    match = _MONTH_RE.fullmatch(period)
    if match is None:
        raise ValueError(f"invalid calendar month id: {period!r}")
    year, month = int(match.group(1)), int(match.group(2))
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    return start, end


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> TypeGuard[int | float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _check_non_negative_int(
    reasons: list[str],
    path: str,
    value: Any,
    *,
    required: bool = True,
) -> None:
    if value is None and not required:
        return
    if not _is_int(value):
        reasons.append(f"{path}: expected integer, got {value!r}")
    elif value < 0:
        reasons.append(f"{path}: negative value {value}")


def _check_non_negative_number(
    reasons: list[str],
    path: str,
    value: Any,
    *,
    required: bool = True,
) -> None:
    if value is None and not required:
        return
    if not _is_number(value):
        reasons.append(f"{path}: expected number, got {value!r}")
    elif value < 0:
        reasons.append(f"{path}: negative value {value}")


def _check_max_hours(
    reasons: list[str],
    path: str,
    value: Any,
    limit: float,
    *,
    required: bool = True,
) -> None:
    if value is None and not required:
        return
    if not _is_number(value):
        reasons.append(f"{path}: expected number, got {value!r}")
    elif value < 0:
        reasons.append(f"{path}: negative value {value}")
    elif value > limit:
        reasons.append(f"{path}: {value} exceeds {limit}")


def _check_pct(reasons: list[str], path: str, value: Any) -> None:
    if value is None:
        return
    if not _is_number(value):
        reasons.append(f"{path}: expected number or null, got {value!r}")
    elif value < 0.0 or value > 100.0:
        reasons.append(f"{path}: {value} outside [0, 100]")


def _check_close(
    reasons: list[str],
    path: str,
    actual: Any,
    expected: float,
    *,
    tolerance: float = 0.15,
) -> None:
    if _is_number(actual) and abs(float(actual) - expected) > tolerance:
        reasons.append(f"{path}: {actual} inconsistent with {expected:.1f} (tolerance {tolerance})")


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _validate_weeks(
    reasons: list[str],
    *,
    weeks: Any,
    period_start: date,
    period_end: date,
    period_covered: Any,
) -> None:
    if not isinstance(weeks, list):
        reasons.append("weeks: expected array")
        return
    if not (WEEK_FRAGMENTS_MIN <= len(weeks) <= WEEK_FRAGMENTS_MAX):
        reasons.append(
            f"weeks: expected {WEEK_FRAGMENTS_MIN}..{WEEK_FRAGMENTS_MAX} fragments, "
            f"got {len(weeks)}"
        )

    expected_sum = 0
    covered_sum = 0
    cursor = period_start
    for index, fragment in enumerate(weeks):
        path = f"weeks[{index}]"
        if not isinstance(fragment, Mapping):
            reasons.append(f"{path}: expected object")
            continue
        start = _parse_date(fragment.get("from"))
        end = _parse_date(fragment.get("to"))
        if start is None or end is None:
            reasons.append(f"{path}: from/to must be ISO dates")
            continue
        if start != cursor:
            reasons.append(f"{path}.from: {start} != expected {cursor}")
        if end < start:
            reasons.append(f"{path}: to {end} before from {start}")
            continue
        cursor = end + timedelta(days=1)
        if end > period_end:
            reasons.append(f"{path}.to: {end} outside period ending {period_end}")
        expected_days = fragment.get("expected_days")
        covered_days = fragment.get("covered_days")
        actual_days = (end - start).days + 1
        _check_non_negative_int(reasons, f"{path}.expected_days", expected_days)
        _check_non_negative_int(reasons, f"{path}.covered_days", covered_days)
        if _is_int(expected_days):
            expected_sum += expected_days
            if expected_days != actual_days:
                reasons.append(
                    f"{path}.expected_days: {expected_days} != fragment length {actual_days}"
                )
        if _is_int(covered_days):
            covered_sum += covered_days
            if _is_int(expected_days) and covered_days != expected_days:
                reasons.append(
                    f"{path}.covered_days: {covered_days} != expected_days {expected_days}"
                )
        coverage = fragment.get("coverage")
        if coverage not in _WEEK_COVERAGE_VALUES:
            reasons.append(f"{path}.coverage: unsupported value {coverage!r}")
        _check_max_hours(
            reasons,
            f"{path}.combined_avg_daily_hours_per_affected_house",
            fragment.get("combined_avg_daily_hours_per_affected_house"),
            MAX_DAILY_HOURS,
            required=False,
        )
        _check_max_hours(
            reasons,
            f"{path}.gpv_avg_daily_outage_hours",
            fragment.get("gpv_avg_daily_outage_hours"),
            MAX_GPV_DAY_HOURS,
            required=False,
        )

    if cursor != period_end + timedelta(days=1):
        reasons.append(f"weeks: fragments end at {cursor - timedelta(days=1)}, not {period_end}")
    period_expected = (period_end - period_start).days + 1
    if expected_sum != period_expected:
        reasons.append(
            f"weeks: sum expected_days {expected_sum} != period.expected_days {period_expected}"
        )
    if _is_int(period_covered) and covered_sum != period_covered:
        reasons.append(
            f"weeks: sum covered_days {covered_sum} != period.covered_days {period_covered}"
        )


def _validate_combined(
    reasons: list[str],
    *,
    kind: StatsKind,
    payload: Mapping[str, Any],
    expected_days: int,
) -> None:
    combined = payload.get("combined")
    if not isinstance(combined, Mapping):
        reasons.append("combined: missing or not an object")
        return
    if combined.get("data_available") is not True:
        reasons.append("combined.data_available: expected true")

    total_registry = combined.get("total_registry_houses")
    affected_field = "affected_houses_week" if kind == "weekly" else "affected_houses_month"
    affected = combined.get(affected_field)
    _check_non_negative_int(reasons, "combined.total_registry_houses", total_registry)
    _check_non_negative_int(reasons, f"combined.{affected_field}", affected)
    _check_non_negative_number(
        reasons,
        "combined.overlap_house_hours",
        combined.get("overlap_house_hours"),
        required=False,
    )
    _check_non_negative_int(
        reasons,
        "combined.unmatched_event_houses",
        combined.get("unmatched_event_houses"),
        required=False,
    )
    if _is_int(total_registry) and _is_int(affected) and affected > total_registry:
        reasons.append(
            f"combined: {affected_field} {affected} > total_registry_houses {total_registry}"
        )

    pct = combined.get("affected_addresses_pct")
    _check_pct(reasons, "combined.affected_addresses_pct", pct)
    if _is_int(total_registry) and total_registry > 0 and _is_int(affected):
        if _is_number(pct):
            expected_pct = round(affected / total_registry * 100.0, 1)
            if abs(float(pct) - expected_pct) > 0.1:
                reasons.append(f"combined.affected_addresses_pct: {pct} != expected {expected_pct}")
        elif pct is None:
            reasons.append(
                "combined.affected_addresses_pct: expected number when "
                "total_registry_houses > 0, got null"
            )
    elif _is_int(total_registry) and total_registry == 0 and pct is not None:
        reasons.append("combined.affected_addresses_pct: expected null when no registry houses")

    total_hours = combined.get("total_house_hours")
    avg = combined.get("avg_hours_per_affected_house")
    max_hours = MAX_PERIOD_HOURS[kind]
    _check_non_negative_number(reasons, "combined.total_house_hours", total_hours)
    _check_max_hours(
        reasons,
        "combined.avg_hours_per_affected_house",
        avg,
        max_hours,
    )
    if _is_int(affected) and affected == 0 and avg not in (None, 0, 0.0):
        reasons.append("combined.avg_hours_per_affected_house: expected 0 when affected=0")

    if kind == "monthly":
        avg_daily = combined.get("avg_daily_hours_per_affected_house")
        _check_max_hours(
            reasons,
            "combined.avg_daily_hours_per_affected_house",
            avg_daily,
            MAX_DAILY_HOURS,
        )
        if (
            expected_days > 0
            and _is_number(avg)
            and _is_number(avg_daily)
            and _is_int(affected)
            and affected > 0
        ):
            _check_close(
                reasons,
                "combined.avg_daily_hours_per_affected_house",
                avg_daily,
                float(avg) / expected_days,
            )
        elif _is_int(affected) and affected == 0 and avg_daily not in (None, 0, 0.0):
            reasons.append(
                "combined.avg_daily_hours_per_affected_house: expected 0 when affected=0"
            )

    by_okruh = combined.get("by_okruh")
    if not isinstance(by_okruh, list):
        if _is_int(affected) and affected > 0 and _is_number(total_hours) and _is_number(avg):
            _check_close(
                reasons,
                "combined.avg_hours_per_affected_house",
                avg,
                float(total_hours) / affected,
            )
        reasons.append("combined.by_okruh: expected array")
        return
    sum_total = 0
    sum_affected = 0
    sum_okruh_hours = 0.0
    all_okruh_hours_valid = True
    for index, row in enumerate(by_okruh):
        path = f"combined.by_okruh[{index}]"
        if not isinstance(row, Mapping):
            all_okruh_hours_valid = False
            reasons.append(f"{path}: expected object")
            continue
        row_total = row.get("total_houses")
        row_affected = row.get("affected_houses")
        _check_non_negative_int(reasons, f"{path}.total_houses", row_total)
        _check_non_negative_int(reasons, f"{path}.affected_houses", row_affected)
        if _is_int(row_total):
            sum_total += row_total
        if _is_int(row_affected):
            sum_affected += row_affected
        if _is_int(row_total) and _is_int(row_affected) and row_affected > row_total:
            reasons.append(f"{path}: affected_houses {row_affected} > total_houses {row_total}")
        row_pct = row.get("affected_addresses_pct")
        _check_pct(reasons, f"{path}.affected_addresses_pct", row_pct)
        row_hours = row.get("total_house_hours")
        row_avg = row.get("avg_hours_per_house")
        _check_non_negative_number(reasons, f"{path}.total_house_hours", row_hours)
        if _is_number(row_hours):
            sum_okruh_hours += float(row_hours)
        else:
            all_okruh_hours_valid = False
        _check_max_hours(reasons, f"{path}.avg_hours_per_house", row_avg, max_hours)
        if (
            _is_int(row_affected)
            and row_affected > 0
            and _is_number(row_hours)
            and _is_number(row_avg)
        ):
            _check_close(
                reasons,
                f"{path}.avg_hours_per_house",
                row_avg,
                float(row_hours) / row_affected,
            )
        elif _is_int(row_affected) and row_affected == 0 and row_avg not in (None, 0, 0.0):
            reasons.append(f"{path}.avg_hours_per_house: expected 0 when affected_houses = 0")
        if _is_int(row_total) and _is_int(row_affected):
            if row_total > 0:
                if _is_number(row_pct):
                    expected_row_pct = round(row_affected / row_total * 100.0, 1)
                    if abs(float(row_pct) - expected_row_pct) > 0.1:
                        reasons.append(
                            f"{path}.affected_addresses_pct: {row_pct} != {expected_row_pct}"
                        )
                elif row_pct is None:
                    reasons.append(
                        f"{path}.affected_addresses_pct: expected number when "
                        "total_houses > 0, got null"
                    )
            elif row_pct is not None:
                reasons.append(
                    f"{path}.affected_addresses_pct: expected null when total_houses = 0"
                )
    if _is_int(total_registry) and sum_total != total_registry:
        reasons.append(
            f"combined.by_okruh: sum total_houses {sum_total} != "
            f"total_registry_houses {total_registry}"
        )
    if _is_int(affected) and sum_affected != affected:
        reasons.append(
            f"combined.by_okruh: sum affected_houses {sum_affected} != {affected_field} {affected}"
        )
    if by_okruh and all_okruh_hours_valid and _is_number(total_hours):
        slack = 0.05 * len(by_okruh) + 0.1
        if sum_okruh_hours > float(total_hours) + slack:
            reasons.append(
                f"combined.by_okruh: sum total_house_hours {sum_okruh_hours:.1f} > "
                f"combined.total_house_hours {total_hours}"
            )
    if _is_int(affected) and affected > 0 and _is_number(avg):
        if by_okruh and all_okruh_hours_valid:
            _check_close(
                reasons,
                "combined.avg_hours_per_affected_house",
                avg,
                sum_okruh_hours / affected,
            )
        elif _is_number(total_hours):
            _check_close(
                reasons,
                "combined.avg_hours_per_affected_house",
                avg,
                float(total_hours) / affected,
            )


def _validate_sections(
    reasons: list[str],
    *,
    kind: StatsKind,
    payload: Mapping[str, Any],
    max_hours: float,
    expected_days: int,
) -> None:
    unique_suffix = "week" if kind == "weekly" else "month"
    unique_field = f"unique_houses_{unique_suffix}"
    for section_name in ("emergency", "planned"):
        section = payload.get(section_name)
        if not isinstance(section, Mapping):
            reasons.append(f"{section_name}: missing or not an object")
            continue
        _check_pct(
            reasons,
            f"{section_name}.affected_addresses_pct",
            section.get("affected_addresses_pct"),
        )
        for field in (
            "events_count",
            "canceled_count",
            "house_outage_occurrences",
            "affected_settlements",
            "open_ended_events_count",
            "telemetry_issues_count",
        ):
            _check_non_negative_int(
                reasons,
                f"{section_name}.{field}",
                section.get(field),
                required=False,
            )
        _check_non_negative_number(
            reasons,
            f"{section_name}.estimated_open_ended_house_hours",
            section.get("estimated_open_ended_house_hours"),
            required=False,
        )
        _check_non_negative_int(
            reasons,
            f"{section_name}.{unique_field}",
            section.get(unique_field),
            required=False,
        )
        section_unique = section.get(unique_field)
        section_hours = section.get("total_house_hours")
        section_avg = section.get("avg_hours_per_affected_house")
        _check_non_negative_number(
            reasons,
            f"{section_name}.total_house_hours",
            section_hours,
            required=False,
        )
        _check_max_hours(
            reasons,
            f"{section_name}.avg_hours_per_affected_house",
            section_avg,
            max_hours,
            required=False,
        )
        if (
            _is_int(section_unique)
            and section_unique > 0
            and _is_number(section_hours)
            and _is_number(section_avg)
        ):
            _check_close(
                reasons,
                f"{section_name}.avg_hours_per_affected_house",
                section_avg,
                float(section_hours) / section_unique,
            )
        elif _is_int(section_unique) and section_unique == 0 and section_avg not in (None, 0, 0.0):
            reasons.append(
                f"{section_name}.avg_hours_per_affected_house: expected 0 when {unique_field}=0"
            )

    gpv = payload.get("gpv")
    if not isinstance(gpv, Mapping):
        reasons.append("gpv: missing or not an object")
        return
    affected_field = "affected_houses_week" if kind == "weekly" else "affected_houses_month"
    _check_non_negative_int(
        reasons,
        f"gpv.{affected_field}",
        gpv.get(affected_field),
        required=False,
    )
    _check_non_negative_int(
        reasons,
        "gpv.covered_days",
        gpv.get("covered_days"),
        required=False,
    )
    _check_non_negative_number(
        reasons,
        "gpv.total_house_hours",
        gpv.get("total_house_hours"),
        required=False,
    )
    _check_max_hours(
        reasons,
        "gpv.avg_hours_per_affected_house",
        gpv.get("avg_hours_per_affected_house"),
        max_hours,
        required=False,
    )
    _check_max_hours(
        reasons,
        "gpv.avg_daily_outage_hours",
        gpv.get("avg_daily_outage_hours"),
        MAX_GPV_DAY_HOURS,
        required=False,
    )
    _check_non_negative_int(
        reasons,
        "gpv.telemetry_issues_count",
        gpv.get("telemetry_issues_count"),
        required=False,
    )
    hours_by_subqueue = gpv.get("total_hours_by_subqueue")
    if isinstance(hours_by_subqueue, Mapping):
        for subqueue, hours in hours_by_subqueue.items():
            _check_non_negative_number(
                reasons,
                f"gpv.total_hours_by_subqueue[{subqueue}]",
                hours,
                required=False,
            )
    combined = payload.get("combined")
    total_registry = (
        combined.get("total_registry_houses") if isinstance(combined, Mapping) else None
    )
    gpv_affected = gpv.get(affected_field)
    if _is_int(total_registry) and _is_int(gpv_affected) and gpv_affected > total_registry:
        reasons.append(
            f"gpv.{affected_field} {gpv_affected} > combined.total_registry_houses {total_registry}"
        )

    # Optional data_contract 1.3 fields: always read via .get(...) so frozen
    # pre-1.3 archives without these keys stay valid.
    houses_by_sq = gpv.get("houses_by_subqueue")
    if houses_by_sq is not None:
        if not isinstance(houses_by_sq, Mapping):
            reasons.append("gpv.houses_by_subqueue: expected object or null")
        else:
            sq_counts: list[int] = []
            for subqueue, count in houses_by_sq.items():
                _check_non_negative_int(
                    reasons,
                    f"gpv.houses_by_subqueue[{subqueue}]",
                    count,
                    required=True,
                )
                if _is_int(count):
                    if _is_int(total_registry) and count > total_registry:
                        reasons.append(
                            f"gpv.houses_by_subqueue[{subqueue}]: {count} > "
                            f"combined.total_registry_houses {total_registry}"
                        )
                    sq_counts.append(count)
            # Multi-subqueue houses belong to 2+ subqueues, so sum >= total
            # (never strict equality).
            if (
                _is_int(total_registry)
                and total_registry > 0
                and len(sq_counts) == len(SUBQUEUE_IDS)
                and all(sq in houses_by_sq and _is_int(houses_by_sq.get(sq)) for sq in SUBQUEUE_IDS)
                and sum(sq_counts) < total_registry
            ):
                reasons.append(
                    f"gpv.houses_by_subqueue: sum {sum(sq_counts)} < "
                    f"combined.total_registry_houses {total_registry}"
                )

    gpv_days = gpv.get("days")
    if isinstance(gpv_days, list):
        all_available_have_matrix = True
        saw_any_matrix = False
        daily_sums: dict[str, float] = {sq: 0.0 for sq in SUBQUEUE_IDS}
        for index, raw_day in enumerate(gpv_days):
            if not isinstance(raw_day, Mapping):
                continue
            day_matrix = raw_day.get("hours_by_subqueue")
            if day_matrix is None:
                if raw_day.get("data_available") is True:
                    all_available_have_matrix = False
                continue
            if not isinstance(day_matrix, Mapping):
                reasons.append(f"gpv.days[{index}].hours_by_subqueue: expected object or null")
                all_available_have_matrix = False
                continue
            saw_any_matrix = True
            for subqueue, hours in day_matrix.items():
                _check_max_hours(
                    reasons,
                    f"gpv.days[{index}].hours_by_subqueue[{subqueue}]",
                    hours,
                    MAX_GPV_DAY_HOURS,
                    required=False,
                )
                if subqueue in daily_sums and _is_number(hours):
                    daily_sums[subqueue] += float(hours)
        if (
            saw_any_matrix
            and all_available_have_matrix
            and len(gpv_days) == expected_days
            and isinstance(hours_by_subqueue, Mapping)
        ):
            for subqueue in SUBQUEUE_IDS:
                expected_total = hours_by_subqueue.get(subqueue)
                if _is_number(expected_total):
                    _check_close(
                        reasons,
                        f"gpv.days.hours_by_subqueue[{subqueue}]",
                        daily_sums[subqueue],
                        float(expected_total),
                        tolerance=0.15,
                    )


def validate_stats_payload(
    kind: StatsKind,
    period: str,
    payload: Mapping[str, Any],
) -> list[str]:
    """Return quality-gate violations for a schema/SHA-verified stats payload.

    This is the pure invariant part of the gate.  Use
    :func:`evaluate_quality_gate` to also verify the expected period and source
    integrity.
    """
    reasons: list[str] = []
    if payload.get("status") != "ok":
        reasons.append(f"status: expected 'ok', got {payload.get('status')!r}")
    period_field = "iso_week" if kind == "weekly" else "month"
    if payload.get(period_field) != period:
        reasons.append(
            f"{period_field}: {payload.get(period_field)!r} != requested period {period!r}"
        )
    try:
        period_start, period_end = period_bounds(kind, period)
    except ValueError as exc:
        reasons.append(f"period: {exc}")
        return reasons
    expected_days = (period_end - period_start).days + 1
    if kind == "weekly" and expected_days != 7:
        reasons.append(f"period: weekly period has {expected_days} days, expected 7")

    period_obj = payload.get("period")
    period_covered: Any = None
    if not isinstance(period_obj, Mapping):
        reasons.append("period: missing or not an object")
    else:
        if period_obj.get("from") != period_start.isoformat():
            reasons.append(
                f"period.from: {period_obj.get('from')!r} != {period_start.isoformat()!r}"
            )
        if period_obj.get("to") != period_end.isoformat():
            reasons.append(f"period.to: {period_obj.get('to')!r} != {period_end.isoformat()!r}")
        period_expected = period_obj.get("expected_days")
        if not _is_int(period_expected):
            reasons.append(f"period.expected_days: expected integer, got {period_expected!r}")
        elif period_expected != expected_days:
            reasons.append(f"period.expected_days: {period_expected!r} != {expected_days}")
        period_covered = period_obj.get("covered_days")
        if not _is_int(period_covered):
            reasons.append(f"period.covered_days: expected integer, got {period_covered!r}")
        elif period_covered != expected_days:
            reasons.append(
                f"period.covered_days: {period_covered!r} != expected_days {expected_days}"
            )
        if period_obj.get("missing_days") != []:
            reasons.append(
                f"period.missing_days: expected [], got {period_obj.get('missing_days')!r}"
            )

    if kind == "monthly":
        _validate_weeks(
            reasons,
            weeks=payload.get("weeks"),
            period_start=period_start,
            period_end=period_end,
            period_covered=period_covered,
        )

    max_hours = MAX_PERIOD_HOURS[kind]
    _validate_combined(
        reasons,
        kind=kind,
        payload=payload,
        expected_days=expected_days,
    )
    _validate_sections(
        reasons,
        kind=kind,
        payload=payload,
        max_hours=max_hours,
        expected_days=expected_days,
    )
    return reasons


def evaluate_quality_gate(
    dataset: StatsDatasetResult,
    *,
    on_date: date,
    expected_period_id: str | None = None,
) -> GateDecision:
    """Evaluate source integrity, expected period and all numeric invariants.

    ``on_date`` is the run date in ``Europe/Kyiv``: the gate expects the
    previous completed ISO week / calendar month.  Pass
    ``expected_period_id`` only for an explicit manual-period selection.
    """
    expected = expected_period_id or expected_period(dataset.kind, on_date)
    reasons: list[str] = []
    if dataset.error is not None:
        reasons.append(f"source: {dataset.error}")
    elif dataset.payload is None:
        reasons.append("source: payload missing")
    else:
        if dataset.period != expected:
            reasons.append(f"period: dataset {dataset.period!r} != expected {expected!r}")
        reasons.extend(validate_stats_payload(dataset.kind, dataset.period, dataset.payload))
    return GateDecision(
        passed=not reasons,
        kind=dataset.kind,
        period=dataset.period,
        expected_period=expected,
        reasons=tuple(reasons),
    )
