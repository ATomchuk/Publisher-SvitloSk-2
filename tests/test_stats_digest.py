"""Quality-gate tests for weekly/monthly statistical digests.

Traceability: REQ-STATS-002, INV-STATS-001, INV-STATS-003
"""

from __future__ import annotations

import calendar
import copy
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from publisher.canonical import sha256_of_dataset
from publisher.errors import SourceUnavailable
from publisher.source import MANIFEST_PATH
from publisher.stats_digest import (
    evaluate_quality_gate,
    expected_monthly_period,
    expected_period,
    expected_weekly_period,
    period_bounds,
    validate_stats_payload,
)
from publisher.stats_source import StatsDatasetResult, StatsSource
from publisher.validation import SchemaValidator

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WEEKLY = "stats-weekly-2026-W51.json"
MONTHLY = "stats-monthly-2026-11.json"
WEEKLY_PATH = "data/archive/stats/weekly/2026-W51.json"
MONTHLY_PATH = "data/archive/stats/monthly/2026-11.json"


class _Fetcher:
    def __init__(self, documents: dict[str, Any]) -> None:
        self._documents = documents

    def fetch_json(self, path: str) -> Any:
        if path not in self._documents:
            raise SourceUnavailable(path)
        return copy.deepcopy(self._documents[path])


def _load(name: str) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return payload


def _source_result(
    payload: dict[str, Any],
    *,
    kind: str,
    period: str,
    path: str,
) -> StatsDatasetResult:
    key = f"stats/{kind}/{period}"
    manifest = {
        "schema_version": "1.0",
        "data_contract": {"major": 1, "minor": 1},
        "generated_at": "2026-12-22T15:00:00+02:00",
        "datasets": {
            key: {
                "path": path,
                "schema_version": "1.0",
                "sha256": sha256_of_dataset(payload),
                "generated_at": "2026-12-22T15:00:00+02:00",
                "date": None,
                "status": payload["status"],
            }
        },
    }
    source = StatsSource(_Fetcher({MANIFEST_PATH: manifest, path: payload}))
    if kind == "weekly":
        return source.fetch_weekly(period)
    return source.fetch_monthly(period)


def _full_month_payload() -> dict[str, Any]:
    """Minimal schema-valid full December 2026 payload for gate boundaries."""
    weeks = [
        ("2026-12-01", "2026-12-06", 6, 6),
        ("2026-12-07", "2026-12-13", 7, 7),
        ("2026-12-14", "2026-12-20", 7, 7),
        ("2026-12-21", "2026-12-27", 7, 7),
        ("2026-12-28", "2026-12-31", 4, 4),
    ]
    subqueue_ids = [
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
    ]
    return {
        "schema_version": "1.0",
        "community_id": "UA68040390000011141",
        "month": "2026-12",
        "period": {
            "from": "2026-12-01",
            "to": "2026-12-31",
            "covered_days": 31,
            "expected_days": 31,
            "missing_days": [],
            "recompute_frozen": True,
        },
        "generated_at": "2027-01-01T00:03:30+02:00",
        "finalized_at": "2027-01-01T00:03:30+02:00",
        "revision": 1,
        "status": "ok",
        "weeks": [
            {
                "from": start,
                "to": end,
                "covered_days": covered,
                "expected_days": expected,
                "coverage": "complete",
                "combined_avg_daily_hours_per_affected_house": 9.7,
                "gpv_avg_daily_outage_hours": 7.0,
            }
            for start, end, covered, expected in weeks
        ],
        "emergency": {
            "data_available": True,
            "coverage": "complete",
            "events_count": 31,
            "canceled_count": 0,
            "affected_settlements": 1,
            "unique_houses_month": 1,
            "house_outage_occurrences": 31,
            "total_house_hours": 300.0,
            "avg_hours_per_affected_house": 300.0,
            "open_ended_events_count": 0,
            "estimated_open_ended_house_hours": 0.0,
            "affected_addresses_pct": 100.0,
            "telemetry_issues_count": 0,
            "peak_day": None,
            "top_settlements": [],
            "days": [],
            "summary_text": "Аварійні за місяць.",
        },
        "planned": {
            "data_available": True,
            "coverage": "state_at_rollover",
            "events_count": 0,
            "canceled_count": 0,
            "affected_settlements": 0,
            "unique_houses_month": 0,
            "house_outage_occurrences": 0,
            "total_house_hours": 0.0,
            "avg_hours_per_affected_house": 0.0,
            "open_ended_events_count": 0,
            "estimated_open_ended_house_hours": 0.0,
            "affected_addresses_pct": 0.0,
            "telemetry_issues_count": 0,
            "peak_day": None,
            "top_settlements": [],
            "days": [],
            "summary_text": "Планові за місяць.",
        },
        "gpv": {
            "data_available": True,
            "coverage": "complete",
            "duration_semantics": "wall_clock_capsules_30m",
            "covered_days": 31,
            "avg_daily_outage_hours": 7.0,
            "total_hours_by_subqueue": {sq: 18.1 for sq in subqueue_ids},
            "days": [],
            "affected_houses_month": 1,
            "total_house_hours": 217.0,
            "avg_hours_per_affected_house": 217.0,
            "registry_reference_version": "2026-12-01",
            "telemetry_issues_count": 0,
            "summary_text": "ГПВ за місяць.",
        },
        "combined": {
            "data_available": True,
            "coverage": "complete",
            "total_registry_houses": 1,
            "affected_houses_month": 1,
            "affected_addresses_pct": 100.0,
            "total_house_hours": 300.0,
            "avg_hours_per_affected_house": 300.0,
            "avg_daily_hours_per_affected_house": 9.7,
            "overlap_house_hours": 0.0,
            "unmatched_event_houses": 0,
            "registry_reference_version": "2026-12-01",
            "by_okruh": [
                {
                    "okruh_id": "city_center",
                    "okruh_name": "м. Старокостянтинів",
                    "total_houses": 1,
                    "affected_houses": 1,
                    "affected_addresses_pct": 100.0,
                    "total_house_hours": 300.0,
                    "avg_hours_per_house": 300.0,
                }
            ],
            "unmatched_by_street": [],
            "summary_text": "Сукупно за місяць.",
        },
    }


def test_expected_period_helpers_cover_boundaries_and_year_rollover() -> None:
    assert expected_weekly_period(date(2026, 12, 22)) == "2026-W51"
    assert expected_weekly_period(date(2026, 12, 21)) == "2026-W51"
    assert expected_weekly_period(date(2026, 12, 20)) == "2026-W50"
    assert expected_weekly_period(date(2027, 1, 4)) == "2026-W53"
    assert expected_monthly_period(date(2027, 1, 1)) == "2026-12"
    assert expected_monthly_period(date(2027, 2, 1)) == "2027-01"
    assert expected_monthly_period(date(2028, 3, 1)) == "2028-02"
    assert expected_period("weekly", date(2027, 1, 1)) == "2026-W52"
    assert period_bounds("weekly", "2026-W51") == (date(2026, 12, 14), date(2026, 12, 20))
    assert period_bounds("monthly", "2028-02") == (date(2028, 2, 1), date(2028, 2, 29))
    with pytest.raises(ValueError):
        period_bounds("weekly", "2026-W54")
    with pytest.raises(ValueError):
        period_bounds("monthly", "2026-13")


def test_live_w51_fixture_passes_gate() -> None:
    payload = _load(WEEKLY)
    result = _source_result(payload, kind="weekly", period="2026-W51", path=WEEKLY_PATH)
    assert result.integrity_ok

    decision = evaluate_quality_gate(result, on_date=date(2026, 12, 22))

    assert decision.passed
    assert decision.reasons == ()
    assert decision.expected_period == "2026-W51"
    assert decision.as_dict()["passed"] is True


def test_live_partial_november_is_blocked_by_gate() -> None:
    payload = _load(MONTHLY)
    result = _source_result(payload, kind="monthly", period="2026-11", path=MONTHLY_PATH)
    assert result.integrity_ok

    decision = evaluate_quality_gate(result, on_date=date(2026, 12, 22))

    assert not decision.passed
    reasons = "\n".join(decision.reasons)
    assert "period.covered_days: 1 != expected_days 30" in reasons
    assert "period.missing_days: expected []" in reasons
    assert "weeks[0].covered_days: 0 != expected_days 1" in reasons


def test_full_month_payload_passes_gate_and_schema() -> None:
    payload = _full_month_payload()
    assert SchemaValidator().validate_parser("stats-monthly.schema.json", payload) == []
    assert validate_stats_payload("monthly", "2026-12", payload) == []

    result = _source_result(
        payload,
        kind="monthly",
        period="2026-12",
        path="data/archive/stats/monthly/2026-12.json",
    )
    decision = evaluate_quality_gate(result, on_date=date(2027, 1, 1))
    assert decision.passed, decision.reasons


def test_gate_accepts_25_175_775_boundaries() -> None:
    monthly = _full_month_payload()
    monthly["weeks"] = [
        {**week, "combined_avg_daily_hours_per_affected_house": 25.0} for week in monthly["weeks"]
    ]
    monthly["emergency"]["total_house_hours"] = 775.0
    monthly["emergency"]["avg_hours_per_affected_house"] = 775.0
    monthly["gpv"]["total_house_hours"] = 775.0
    monthly["gpv"]["avg_hours_per_affected_house"] = 775.0
    monthly["gpv"]["avg_daily_outage_hours"] = 24.0
    monthly["combined"].update(
        total_house_hours=775.0,
        avg_hours_per_affected_house=775.0,
        avg_daily_hours_per_affected_house=25.0,
        by_okruh=[
            {
                **monthly["combined"]["by_okruh"][0],
                "total_house_hours": 775.0,
                "avg_hours_per_house": 775.0,
            }
        ],
    )
    assert validate_stats_payload("monthly", "2026-12", monthly) == []

    weekly = _boundary_weekly()
    assert validate_stats_payload("weekly", "2026-W51", weekly) == []


def test_gate_rejects_values_over_25_175_775() -> None:
    monthly = _full_month_payload()
    monthly["emergency"]["total_house_hours"] = 775.1
    monthly["emergency"]["avg_hours_per_affected_house"] = 775.1
    monthly["gpv"]["total_house_hours"] = 775.1
    monthly["gpv"]["avg_hours_per_affected_house"] = 775.1
    monthly["combined"].update(
        total_house_hours=775.1,
        avg_hours_per_affected_house=775.1,
        avg_daily_hours_per_affected_house=25.1,
        by_okruh=[
            {
                **monthly["combined"]["by_okruh"][0],
                "total_house_hours": 775.1,
                "avg_hours_per_house": 775.1,
            }
        ],
    )
    reasons = "\n".join(validate_stats_payload("monthly", "2026-12", monthly))
    assert "combined.avg_hours_per_affected_house: 775.1 exceeds 775.0" in reasons
    assert "combined.avg_daily_hours_per_affected_house: 25.1 exceeds 25.0" in reasons

    weekly = _boundary_weekly()
    weekly["combined"].update(
        total_house_hours=175.1,
        avg_hours_per_affected_house=175.1,
        by_okruh=[
            {
                **weekly["combined"]["by_okruh"][0],
                "total_house_hours": 175.1,
                "avg_hours_per_house": 175.1,
            }
        ],
    )
    assert any(
        "combined.avg_hours_per_affected_house: 175.1 exceeds 175.0" in reason
        for reason in validate_stats_payload("weekly", "2026-W51", weekly)
    )


def _boundary_weekly() -> dict[str, Any]:
    payload = _load(WEEKLY)
    payload["combined"].update(
        total_registry_houses=1,
        affected_houses_week=1,
        affected_addresses_pct=100.0,
        total_house_hours=175.0,
        avg_hours_per_affected_house=175.0,
        overlap_house_hours=0.0,
        unmatched_event_houses=0,
        by_okruh=[
            {
                "okruh_id": "city_center",
                "okruh_name": "м. Старокостянтинів",
                "total_houses": 1,
                "affected_houses": 1,
                "affected_addresses_pct": 100.0,
                "total_house_hours": 175.0,
                "avg_hours_per_house": 175.0,
            }
        ],
        unmatched_by_street=[],
    )
    payload["gpv"]["affected_houses_week"] = 1
    if isinstance(payload["gpv"].get("houses_by_subqueue"), dict):
        payload["gpv"]["houses_by_subqueue"] = {
            sq: 1 for sq in payload["gpv"]["houses_by_subqueue"]
        }
    return payload


def test_gate_rejects_bad_okruh_sums_and_expected_days() -> None:
    weekly = _load(WEEKLY)
    weekly["combined"]["by_okruh"][0]["affected_houses"] += 1
    reasons = "\n".join(validate_stats_payload("weekly", "2026-W51", weekly))
    assert "affected_houses 6278 > total_houses 6277" in reasons
    assert "sum affected_houses" in reasons

    monthly = _full_month_payload()
    monthly["period"]["expected_days"] = 30
    reasons = "\n".join(validate_stats_payload("monthly", "2026-12", monthly))
    assert "period.expected_days: 30 != 31" in reasons


def test_gate_rejects_period_mismatch_and_source_error() -> None:
    payload = _load(WEEKLY)
    result = _source_result(payload, kind="weekly", period="2026-W51", path=WEEKLY_PATH)

    wrong_week = evaluate_quality_gate(result, on_date=date(2026, 12, 29))
    assert not wrong_week.passed
    assert any("expected '2026-W52'" in reason for reason in wrong_week.reasons)

    missing = evaluate_quality_gate(
        StatsDatasetResult(kind="weekly", period="2026-W51", error="sha_mismatch"),
        on_date=date(2026, 12, 22),
    )
    assert not missing.passed
    assert "source: sha_mismatch" in missing.reasons


def test_gate_rejects_negative_counts_and_bad_percentages() -> None:
    weekly = _load(WEEKLY)
    weekly["emergency"]["events_count"] = -1
    weekly["combined"]["by_okruh"][0]["affected_addresses_pct"] = 100.1
    reasons = "\n".join(validate_stats_payload("weekly", "2026-W51", weekly))
    assert "emergency.events_count: negative value -1" in reasons
    assert "affected_addresses_pct: 100.1 outside [0, 100]" in reasons


def test_gate_rejects_section_average_inconsistent_with_total() -> None:
    weekly = _load(WEEKLY)
    weekly["emergency"]["total_house_hours"] = 1.0
    reasons = validate_stats_payload("weekly", "2026-W51", weekly)
    assert any(
        reason.startswith("emergency.avg_hours_per_affected_house:") and "inconsistent" in reason
        for reason in reasons
    )


# ---------------------------------------------------------------------------
# Gate parity: calendar expected_days, completeness, fragments, sums,
# averages and percentages
# ---------------------------------------------------------------------------


def _month_fragments(period: str) -> list[tuple[str, str]]:
    """Return contiguous Monday-Sunday (clipped) fragments covering a month."""
    start, end = period_bounds("monthly", period)
    fragments: list[tuple[str, str]] = []
    cursor = start
    while cursor <= end:
        week_end = min(cursor + timedelta(days=6 - cursor.weekday()), end)
        fragments.append((cursor.isoformat(), week_end.isoformat()))
        cursor = week_end + timedelta(days=1)
    return fragments


def _fragments_for(
    spans: list[tuple[str, str]],
    *,
    combined_avg: float = 9.7,
    gpv_avg: float = 7.0,
) -> list[dict[str, Any]]:
    """Build week fragments whose expected/covered days equal the span length."""
    fragments: list[dict[str, Any]] = []
    for start, end in spans:
        length = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        fragments.append(
            {
                "from": start,
                "to": end,
                "covered_days": max(length, 0),
                "expected_days": max(length, 0),
                "coverage": "complete",
                "combined_avg_daily_hours_per_affected_house": combined_avg,
                "gpv_avg_daily_outage_hours": gpv_avg,
            }
        )
    return fragments


def _month_payload(period: str) -> dict[str, Any]:
    """Schema-valid full-month payload for any calendar month (hours = 0/300)."""
    payload = _full_month_payload()
    start, end = period_bounds("monthly", period)
    expected_days = (end - start).days + 1
    payload["month"] = period
    payload["period"].update(
        {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "covered_days": expected_days,
            "expected_days": expected_days,
            "missing_days": [],
        }
    )
    payload["weeks"] = _fragments_for(_month_fragments(period))
    payload["combined"]["avg_daily_hours_per_affected_house"] = round(300.0 / expected_days, 1)
    return payload


def _next_month_start(period: str) -> date:
    _, end = period_bounds("monthly", period)
    return end + timedelta(days=1)


def _set_path(payload: dict[str, Any], path: tuple[str | int, ...], value: Any) -> None:
    target: Any = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


@pytest.mark.parametrize(
    ("period", "expected_days", "fragment_count"),
    [
        ("2026-02", 28, 5),
        ("2029-02", 28, 5),
        ("2028-02", 29, 5),
        ("2026-04", 30, 5),
        ("2026-11", 30, 6),
        ("2027-01", 31, 5),
        ("2027-02", 28, 4),
        ("2026-03", 31, 6),
    ],
)
def test_monthly_gate_uses_calendar_expected_days_and_week_fragments(
    period: str, expected_days: int, fragment_count: int
) -> None:
    payload = _month_payload(period)
    assert SchemaValidator().validate_parser("stats-monthly.schema.json", payload) == []
    assert calendar.monthrange(int(period[:4]), int(period[5:7]))[1] == expected_days
    assert payload["period"]["expected_days"] == expected_days
    assert payload["period"]["covered_days"] == expected_days
    assert len(payload["weeks"]) == fragment_count
    assert sum(week["expected_days"] for week in payload["weeks"]) == expected_days
    assert sum(week["covered_days"] for week in payload["weeks"]) == expected_days
    spans = _month_fragments(period)
    assert spans[0][0] == payload["period"]["from"]
    assert spans[-1][1] == payload["period"]["to"]

    assert validate_stats_payload("monthly", period, payload) == []

    result = _source_result(
        payload,
        kind="monthly",
        period=period,
        path=f"data/archive/stats/monthly/{period}.json",
    )
    decision = evaluate_quality_gate(result, on_date=_next_month_start(period))
    assert decision.passed, decision.reasons
    assert decision.expected_period == period


@pytest.mark.parametrize(
    ("period", "expected_days"),
    [("2026-02", 28), ("2028-02", 29), ("2026-04", 30), ("2027-01", 31)],
)
def test_monthly_gate_rejects_non_calendar_expected_days(period: str, expected_days: int) -> None:
    shorter = _month_payload(period)
    shorter["period"]["expected_days"] = expected_days - 1
    reasons = "\n".join(validate_stats_payload("monthly", period, shorter))
    assert f"period.expected_days: {expected_days - 1} != {expected_days}" in reasons

    longer = _month_payload(period)
    longer["period"]["expected_days"] = expected_days + 1
    reasons = "\n".join(validate_stats_payload("monthly", period, longer))
    assert f"period.expected_days: {expected_days + 1} != {expected_days}" in reasons


def test_expected_monthly_period_is_previous_calendar_month_in_gate() -> None:
    january = _month_payload("2027-01")
    result = _source_result(
        january,
        kind="monthly",
        period="2027-01",
        path="data/archive/stats/monthly/2027-01.json",
    )

    fresh = evaluate_quality_gate(result, on_date=date(2027, 2, 1))
    assert fresh.passed, fresh.reasons
    assert fresh.expected_period == "2027-01"

    stale = evaluate_quality_gate(result, on_date=date(2027, 3, 1))
    assert not stale.passed
    assert stale.expected_period == "2027-02"
    assert any("expected '2027-02'" in reason for reason in stale.reasons)


def test_gate_allows_status_ok_only_with_full_coverage_and_no_missing_days() -> None:
    waiting = _month_payload("2026-12")
    waiting["status"] = "waiting"
    assert validate_stats_payload("monthly", "2026-12", waiting) == [
        "status: expected 'ok', got 'waiting'"
    ]

    partial = _month_payload("2026-12")
    partial["status"] = "ok"
    partial["period"]["covered_days"] = 30
    partial["period"]["missing_days"] = ["2026-12-31"]
    partial["weeks"][-1]["covered_days"] = 3
    reasons = validate_stats_payload("monthly", "2026-12", partial)
    assert "period.covered_days: 30 != expected_days 31" in reasons
    assert "period.missing_days: expected [], got ['2026-12-31']" in reasons
    assert "weeks[4].covered_days: 3 != expected_days 4" in reasons
    assert not any(reason.startswith("status:") for reason in reasons)

    missing_days_claim = _month_payload("2026-12")
    missing_days_claim["period"]["missing_days"] = ["2026-12-01"]
    assert validate_stats_payload("monthly", "2026-12", missing_days_claim) == [
        "period.missing_days: expected [], got ['2026-12-01']"
    ]

    weekly_waiting = _load(WEEKLY)
    weekly_waiting["status"] = "waiting"
    assert validate_stats_payload("weekly", "2026-W51", weekly_waiting) == [
        "status: expected 'ok', got 'waiting'"
    ]

    weekly_partial = _load(WEEKLY)
    weekly_partial["period"].update(covered_days=6, missing_days=["2026-12-20"])
    reasons = validate_stats_payload("weekly", "2026-W51", weekly_partial)
    assert "period.covered_days: 6 != expected_days 7" in reasons
    assert "period.missing_days: expected [], got ['2026-12-20']" in reasons
    assert not any(reason.startswith("status:") for reason in reasons)

    weekly_missing_claim = _load(WEEKLY)
    weekly_missing_claim["period"]["missing_days"] = ["2026-12-14"]
    assert validate_stats_payload("weekly", "2026-W51", weekly_missing_claim) == [
        "period.missing_days: expected [], got ['2026-12-14']"
    ]


@pytest.mark.parametrize("field", ["expected_days", "covered_days"])
def test_gate_rejects_non_integer_period_day_counts(field: str) -> None:
    monthly = _month_payload("2026-12")
    monthly["period"][field] = 31.0
    assert validate_stats_payload("monthly", "2026-12", monthly) == [
        f"period.{field}: expected integer, got 31.0"
    ]

    weekly = _load(WEEKLY)
    weekly["period"][field] = 7.0
    assert validate_stats_payload("weekly", "2026-W51", weekly) == [
        f"period.{field}: expected integer, got 7.0"
    ]


def test_monthly_gate_requires_4_to_6_fragments() -> None:
    three = _month_payload("2026-12")
    three["weeks"] = _fragments_for(
        [
            ("2026-12-01", "2026-12-10"),
            ("2026-12-11", "2026-12-20"),
            ("2026-12-21", "2026-12-31"),
        ]
    )
    assert validate_stats_payload("monthly", "2026-12", three) == [
        "weeks: expected 4..6 fragments, got 3"
    ]

    seven = _month_payload("2026-12")
    seven["weeks"] = _fragments_for(
        [
            ("2026-12-01", "2026-12-04"),
            ("2026-12-05", "2026-12-08"),
            ("2026-12-09", "2026-12-12"),
            ("2026-12-13", "2026-12-16"),
            ("2026-12-17", "2026-12-20"),
            ("2026-12-21", "2026-12-25"),
            ("2026-12-26", "2026-12-31"),
        ]
    )
    assert validate_stats_payload("monthly", "2026-12", seven) == [
        "weeks: expected 4..6 fragments, got 7"
    ]

    assert len(_month_payload("2027-02")["weeks"]) == 4
    assert len(_month_payload("2026-03")["weeks"]) == 6


def test_monthly_gate_rejects_non_contiguous_fragments() -> None:
    gap = _month_payload("2026-12")
    gap["weeks"] = _fragments_for(
        [
            ("2026-12-01", "2026-12-06"),
            ("2026-12-08", "2026-12-14"),
            ("2026-12-15", "2026-12-21"),
            ("2026-12-22", "2026-12-27"),
            ("2026-12-28", "2026-12-31"),
        ]
    )
    reasons = validate_stats_payload("monthly", "2026-12", gap)
    assert "weeks[1].from: 2026-12-08 != expected 2026-12-07" in reasons
    assert "weeks: sum expected_days 30 != period.expected_days 31" in reasons
    assert "weeks: sum covered_days 30 != period.covered_days 31" in reasons

    overlap = _month_payload("2026-12")
    overlap["weeks"] = _fragments_for(
        [
            ("2026-12-01", "2026-12-06"),
            ("2026-12-06", "2026-12-12"),
            ("2026-12-13", "2026-12-19"),
            ("2026-12-20", "2026-12-26"),
            ("2026-12-27", "2026-12-31"),
        ]
    )
    reasons = validate_stats_payload("monthly", "2026-12", overlap)
    assert "weeks[1].from: 2026-12-06 != expected 2026-12-07" in reasons
    assert "weeks: sum expected_days 32 != period.expected_days 31" in reasons

    late_start = _month_payload("2026-12")
    late_start["weeks"] = _fragments_for(
        [
            ("2026-12-02", "2026-12-06"),
            ("2026-12-07", "2026-12-13"),
            ("2026-12-14", "2026-12-20"),
            ("2026-12-21", "2026-12-27"),
            ("2026-12-28", "2026-12-31"),
        ]
    )
    reasons = validate_stats_payload("monthly", "2026-12", late_start)
    assert "weeks[0].from: 2026-12-02 != expected 2026-12-01" in reasons
    assert "weeks: sum expected_days 30 != period.expected_days 31" in reasons

    early_end = _month_payload("2026-12")
    early_end["weeks"] = _fragments_for(
        [
            ("2026-12-01", "2026-12-06"),
            ("2026-12-07", "2026-12-13"),
            ("2026-12-14", "2026-12-20"),
            ("2026-12-21", "2026-12-27"),
            ("2026-12-28", "2026-12-30"),
        ]
    )
    reasons = validate_stats_payload("monthly", "2026-12", early_end)
    assert "weeks: fragments end at 2026-12-30, not 2026-12-31" in reasons
    assert "weeks: sum expected_days 30 != period.expected_days 31" in reasons

    beyond = _month_payload("2026-12")
    beyond["weeks"] = _fragments_for(
        [
            ("2026-12-01", "2026-12-06"),
            ("2026-12-07", "2026-12-13"),
            ("2026-12-14", "2026-12-20"),
            ("2026-12-21", "2026-12-27"),
            ("2026-12-28", "2027-01-02"),
        ]
    )
    reasons = validate_stats_payload("monthly", "2026-12", beyond)
    assert "weeks[4].to: 2027-01-02 outside period ending 2026-12-31" in reasons
    assert "weeks: sum expected_days 33 != period.expected_days 31" in reasons
    assert "weeks: fragments end at 2027-01-02, not 2026-12-31" in reasons


def test_monthly_gate_rejects_fragment_expected_covered_and_sum_mismatches() -> None:
    expected_wrong = _month_payload("2026-12")
    expected_wrong["weeks"][0]["expected_days"] = 5
    expected_wrong["weeks"][0]["covered_days"] = 5
    reasons = validate_stats_payload("monthly", "2026-12", expected_wrong)
    assert "weeks[0].expected_days: 5 != fragment length 6" in reasons
    assert "weeks: sum expected_days 30 != period.expected_days 31" in reasons
    assert "weeks: sum covered_days 30 != period.covered_days 31" in reasons

    covered_wrong = _month_payload("2026-12")
    covered_wrong["weeks"][1]["covered_days"] = 6
    reasons = validate_stats_payload("monthly", "2026-12", covered_wrong)
    assert "weeks[1].covered_days: 6 != expected_days 7" in reasons
    assert "weeks: sum covered_days 30 != period.covered_days 31" in reasons

    covered_over = _month_payload("2026-12")
    covered_over["weeks"][1]["covered_days"] = 8
    reasons = validate_stats_payload("monthly", "2026-12", covered_over)
    assert "weeks[1].covered_days: 8 != expected_days 7" in reasons
    assert "weeks: sum covered_days 32 != period.covered_days 31" in reasons

    non_int = _month_payload("2026-12")
    non_int["weeks"][0]["expected_days"] = "six"
    reasons = validate_stats_payload("monthly", "2026-12", non_int)
    assert "weeks[0].expected_days: expected integer, got 'six'" in reasons
    assert "weeks: sum expected_days 25 != period.expected_days 31" in reasons


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (
            ("combined", "avg_hours_per_affected_house"),
            250.0,
            "combined.avg_hours_per_affected_house: 250.0 inconsistent with 300.0 (tolerance 0.15)",
        ),
        (
            ("combined", "avg_daily_hours_per_affected_house"),
            8.0,
            "combined.avg_daily_hours_per_affected_house: 8.0 inconsistent with 9.7 "
            "(tolerance 0.15)",
        ),
        (
            ("combined", "by_okruh", 0, "avg_hours_per_house"),
            250.0,
            "combined.by_okruh[0].avg_hours_per_house: 250.0 inconsistent with 300.0 "
            "(tolerance 0.15)",
        ),
        (
            ("emergency", "avg_hours_per_affected_house"),
            250.0,
            "emergency.avg_hours_per_affected_house: 250.0 inconsistent with 300.0 "
            "(tolerance 0.15)",
        ),
        (
            ("combined", "affected_addresses_pct"),
            50.0,
            "combined.affected_addresses_pct: 50.0 != expected 100.0",
        ),
        (
            ("combined", "by_okruh", 0, "affected_addresses_pct"),
            50.0,
            "combined.by_okruh[0].affected_addresses_pct: 50.0 != 100.0",
        ),
        (
            ("combined", "affected_addresses_pct"),
            None,
            "combined.affected_addresses_pct: expected number when "
            "total_registry_houses > 0, got null",
        ),
        (
            ("combined", "by_okruh", 0, "affected_addresses_pct"),
            None,
            "combined.by_okruh[0].affected_addresses_pct: expected number when "
            "total_houses > 0, got null",
        ),
    ],
)
def test_gate_rejects_inconsistent_monthly_averages_and_percentages(
    path: tuple[str | int, ...], value: Any, expected: str
) -> None:
    payload = _month_payload("2026-12")
    _set_path(payload, path, value)
    reasons = validate_stats_payload("monthly", "2026-12", payload)
    assert expected in reasons


def test_gate_rejects_inconsistent_weekly_averages_and_percentages() -> None:
    pct = _load(WEEKLY)
    pct["combined"]["affected_addresses_pct"] = 50.0
    reasons = validate_stats_payload("weekly", "2026-W51", pct)
    assert "combined.affected_addresses_pct: 50.0 != expected 100.0" in reasons

    row_pct = _load(WEEKLY)
    row_pct["combined"]["by_okruh"][0]["affected_addresses_pct"] = 50.0
    reasons = validate_stats_payload("weekly", "2026-W51", row_pct)
    assert "combined.by_okruh[0].affected_addresses_pct: 50.0 != 100.0" in reasons

    avg = _load(WEEKLY)
    avg["combined"]["avg_hours_per_affected_house"] = 1.0
    reasons = validate_stats_payload("weekly", "2026-W51", avg)
    assert (
        "combined.avg_hours_per_affected_house: 1.0 inconsistent with 52.5 (tolerance 0.15)"
    ) in reasons


def _zero_registry_month_payload() -> dict[str, Any]:
    """Full December payload for a community whose registry has no houses."""
    payload = _month_payload("2026-12")
    payload["emergency"].update(
        events_count=0,
        house_outage_occurrences=0,
        unique_houses_month=0,
        affected_addresses_pct=None,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
    )
    payload["planned"].update(
        unique_houses_month=0,
        affected_addresses_pct=None,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
    )
    payload["gpv"].update(
        affected_houses_month=0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        avg_daily_outage_hours=0.0,
        total_hours_by_subqueue={key: 0.0 for key in payload["gpv"]["total_hours_by_subqueue"]},
    )
    payload["combined"].update(
        total_registry_houses=0,
        affected_houses_month=0,
        affected_addresses_pct=None,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        avg_daily_hours_per_affected_house=0.0,
        overlap_house_hours=0.0,
        unmatched_event_houses=0,
        by_okruh=[
            {
                "okruh_id": "empty",
                "okruh_name": "Без будинків",
                "total_houses": 0,
                "affected_houses": 0,
                "affected_addresses_pct": None,
                "total_house_hours": 0.0,
                "avg_hours_per_house": 0.0,
            }
        ],
    )
    return payload


def test_gate_zero_registry_requires_null_percentages_and_zero_averages() -> None:
    payload = _zero_registry_month_payload()
    assert validate_stats_payload("monthly", "2026-12", payload) == []

    combined_pct = copy.deepcopy(payload)
    combined_pct["combined"]["affected_addresses_pct"] = 0.0
    assert validate_stats_payload("monthly", "2026-12", combined_pct) == [
        "combined.affected_addresses_pct: expected null when no registry houses"
    ]

    row_pct = copy.deepcopy(payload)
    row_pct["combined"]["by_okruh"][0]["affected_addresses_pct"] = 0.0
    assert validate_stats_payload("monthly", "2026-12", row_pct) == [
        "combined.by_okruh[0].affected_addresses_pct: expected null when total_houses = 0"
    ]

    row_avg = copy.deepcopy(payload)
    row_avg["combined"]["by_okruh"][0]["avg_hours_per_house"] = 5.0
    assert validate_stats_payload("monthly", "2026-12", row_avg) == [
        "combined.by_okruh[0].avg_hours_per_house: expected 0 when affected_houses = 0"
    ]


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (
            ("combined", "overlap_house_hours"),
            -1.0,
            "combined.overlap_house_hours: negative value -1.0",
        ),
        (
            ("combined", "unmatched_event_houses"),
            -1,
            "combined.unmatched_event_houses: negative value -1",
        ),
        (
            ("emergency", "affected_settlements"),
            -1,
            "emergency.affected_settlements: negative value -1",
        ),
        (
            ("emergency", "open_ended_events_count"),
            -1,
            "emergency.open_ended_events_count: negative value -1",
        ),
        (
            ("emergency", "estimated_open_ended_house_hours"),
            -1.0,
            "emergency.estimated_open_ended_house_hours: negative value -1.0",
        ),
        (
            ("emergency", "telemetry_issues_count"),
            -1,
            "emergency.telemetry_issues_count: negative value -1",
        ),
        (
            ("gpv", "telemetry_issues_count"),
            -1,
            "gpv.telemetry_issues_count: negative value -1",
        ),
        (
            ("gpv", "total_hours_by_subqueue", "1.1"),
            -1.0,
            "gpv.total_hours_by_subqueue[1.1]: negative value -1.0",
        ),
    ],
)
def test_gate_rejects_negative_counters_and_hours(
    path: tuple[str | int, ...], value: Any, expected: str
) -> None:
    payload = _month_payload("2026-12")
    _set_path(payload, path, value)
    reasons = validate_stats_payload("monthly", "2026-12", payload)
    assert expected in reasons


def test_waiting_monthly_draft_is_authentic_but_gate_blocks_publication() -> None:
    payload = _month_payload("2026-12")
    payload["status"] = "waiting"
    result = _source_result(
        payload,
        kind="monthly",
        period="2026-12",
        path="data/archive/stats/monthly/2026-12.json",
    )
    assert result.integrity_ok

    decision = evaluate_quality_gate(result, on_date=date(2027, 1, 1))

    assert not decision.passed
    assert decision.reasons == ("status: expected 'ok', got 'waiting'",)
    assert decision.as_dict()["reasons"] == ["status: expected 'ok', got 'waiting'"]


def test_gate_validates_optional_houses_and_hours_by_subqueue_v1_3() -> None:
    payload = _load(WEEKLY)
    assert validate_stats_payload("weekly", "2026-W51", payload) == []

    # Multi-subqueue overlap (sum > total_registry_houses) is valid.
    assert (
        sum(payload["gpv"]["houses_by_subqueue"].values())
        > payload["combined"]["total_registry_houses"]
    )
    assert validate_stats_payload("weekly", "2026-W51", payload) == []

    # Frozen pre-1.3 archive without both optional keys must still pass.
    frozen = copy.deepcopy(payload)
    frozen["gpv"].pop("houses_by_subqueue", None)
    for day_row in frozen["gpv"]["days"]:
        day_row.pop("hours_by_subqueue", None)
    assert SchemaValidator().validate_parser("stats-weekly.schema.json", frozen) == []
    assert validate_stats_payload("weekly", "2026-W51", frozen) == []

    # Single subqueue > total_registry_houses is rejected.
    too_many = copy.deepcopy(payload)
    too_many["gpv"]["houses_by_subqueue"]["1.1"] = too_many["combined"]["total_registry_houses"] + 1
    assert any(
        "houses_by_subqueue[1.1]" in r
        for r in validate_stats_payload("weekly", "2026-W51", too_many)
    )

    # Sum < total_registry_houses is rejected.
    too_few = copy.deepcopy(payload)
    too_few["gpv"]["houses_by_subqueue"] = {sq: 100 for sq in too_few["gpv"]["houses_by_subqueue"]}
    assert any(
        "houses_by_subqueue: sum" in r
        for r in validate_stats_payload("weekly", "2026-W51", too_few)
    )

    # Out-of-range hours_by_subqueue (>24) is rejected.
    bad_hour = copy.deepcopy(payload)
    bad_hour["gpv"]["days"][0]["hours_by_subqueue"]["1.1"] = 25.0
    assert any(
        "hours_by_subqueue[1.1]: 25.0 exceeds 24.0" in r
        for r in validate_stats_payload("weekly", "2026-W51", bad_hour)
    )

    # Daily hours sum mismatch with total_hours_by_subqueue is rejected.
    bad_sum = copy.deepcopy(payload)
    bad_sum["gpv"]["days"][0]["hours_by_subqueue"]["1.1"] += 2.0
    assert any(
        "gpv.days.hours_by_subqueue[1.1]" in r
        for r in validate_stats_payload("weekly", "2026-W51", bad_sum)
    )


def test_gate_accepts_monthly_unmatched_hours_above_okruh_sum() -> None:
    payload = _month_payload("2026-12")
    affected = payload["combined"]["affected_houses_month"]
    okruh_hours = sum(row["total_house_hours"] for row in payload["combined"]["by_okruh"])
    # Simulate unmatched event houses adding ~0.5h/house to total_house_hours
    # while avg_hours_per_affected_house stays based on registry-matched okruh hours.
    payload["combined"]["unmatched_event_houses"] = 437
    payload["combined"]["total_house_hours"] = round(okruh_hours + affected * 0.5, 1)
    payload["combined"]["avg_hours_per_affected_house"] = round(okruh_hours / affected, 1)
    assert validate_stats_payload("monthly", "2026-12", payload) == []


def test_gate_rejects_okruh_hours_exceeding_combined_total() -> None:
    payload = _month_payload("2026-12")
    payload["combined"]["by_okruh"][0]["total_house_hours"] += 50.0
    reasons = validate_stats_payload("monthly", "2026-12", payload)
    assert any(
        r.startswith("combined.by_okruh: sum total_house_hours")
        and "> combined.total_house_hours" in r
        for r in reasons
    )
