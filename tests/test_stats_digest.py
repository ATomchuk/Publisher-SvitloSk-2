"""Quality-gate tests for weekly/monthly statistical digests.

Traceability: REQ-STATS-002, INV-STATS-001
"""

from __future__ import annotations

import copy
import json
from datetime import date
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
