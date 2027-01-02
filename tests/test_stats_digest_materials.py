"""Text-material tests for statistical digests (weekly and monthly).

Covers Ukrainian number/date/plural formatting, the Telegram HTML caption limit,
structural-only extraction (never parser ``summary_text``), monthly calendar
fragments and fail-closed validation of partial/invalid payloads.

Traceability: REQ-STATS-006, INV-STATS-003.
"""

from __future__ import annotations

import ast
import calendar
import copy
import dataclasses
import html
import json
import re
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from publisher.messages import load_catalog, msg
from publisher.stats_digest import validate_stats_payload
from publisher.stats_digest_materials import (
    TELEGRAM_CAPTION_LIMIT,
    DigestTexts,
    build_digest_texts,
    build_facebook_monthly_text,
    build_monthly_telegram_posts,
    extract_digest_data,
    format_decimal,
    format_int,
    format_pct,
    load_qr_url,
    period_label,
    plural_days,
    plural_events,
    plural_houses,
    range_label,
    weekday_label,
)
from publisher.telegram_materials import visible_len
from publisher.validation import SchemaValidator

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
WEEKLY_PERIOD = "2026-W51"
DECEMBER = "2026-12"
SENTINEL = "PARSER_SUMMARY_MUST_NOT_BE_USED"
DESIGN = json.loads((ROOT / "design" / "design.json").read_text(encoding="utf-8"))
APP_URL = str(DESIGN["qr"]["url"])
TOTAL_REGISTRY = 14884

# Full-month synthetic fixtures. They are schema-valid and pass the publisher
# gate (the real November fixture is a partial month and is used as a rejection
# case only). Months cover 5, 4 and 6 calendar fragments respectively.
_MONTH_SPECS: dict[str, dict[str, Any]] = {
    DECEMBER: {
        "weeks": [
            ("2026-12-01", "2026-12-06", 6.8, 6.4),
            ("2026-12-07", "2026-12-13", 8.2, 7.9),
            ("2026-12-14", "2026-12-20", 7.5, 7.2),
            ("2026-12-21", "2026-12-27", 8.8, 8.5),
            ("2026-12-28", "2026-12-31", 5.1, 4.8),
        ],
        "gpv_days": [
            6.4,
            6.8,
            6.2,
            6.0,
            7.1,
            5.9,
            7.9,
            8.1,
            7.8,
            8.3,
            8.0,
            7.6,
            7.6,
            2.8,
            4.2,
            10.0,
            13.3,
            10.6,
            4.7,
            4.7,
            8.4,
            8.6,
            8.7,
            8.3,
            8.5,
            8.6,
            8.4,
            5.2,
            4.8,
            4.6,
            4.6,
        ],
    },
    "2027-02": {
        "weeks": [
            ("2027-02-01", "2027-02-07", 6.1, 6.1),
            ("2027-02-08", "2027-02-14", 7.4, 7.4),
            ("2027-02-15", "2027-02-21", 8.2, 8.2),
            ("2027-02-22", "2027-02-28", 5.3, 5.3),
        ],
        "gpv_days": [6.1] * 7 + [7.4] * 7 + [8.2] * 7 + [5.3] * 7,
    },
    "2027-08": {
        "weeks": [
            ("2027-08-01", "2027-08-01", 5.5, 5.2),
            ("2027-08-02", "2027-08-08", 6.8, 6.5),
            ("2027-08-09", "2027-08-15", 7.9, 7.6),
            ("2027-08-16", "2027-08-22", 8.8, 8.5),
            ("2027-08-23", "2027-08-29", 6.9, 6.6),
            ("2027-08-30", "2027-08-31", 5.1, 4.8),
        ],
        "gpv_days": [5.2] + [6.5] * 7 + [7.6] * 7 + [8.5] * 7 + [6.6] * 7 + [4.8] * 2,
    },
}

_EMERGENCY_SETTLEMENTS = [
    ("UA68040390010084208", "м. Старокостянтинів", 18, 2400, 9000.0),
    ("UA68040390190072798", "с. Демківці", 6, 850, 3100.0),
    ("UA68040390230066077", "с. Жабче", 6, 700, 2800.0),
    ("UA68040390560094489", "с. Радківці", 5, 520, 2100.0),
    ("UA68040390650033566", "с. Хутори", 4, 480, 1900.0),
    ("UA68040390320027104", "с. Красносілка", 4, 450, 1700.0),
]
_PLANNED_SETTLEMENTS = [
    ("UA68040390010084208", "м. Старокостянтинів", 36, 2400, 23800.0),
    ("UA68040390390071245", "с. Малий Чернятин", 8, 500, 3600.0),
    ("UA68040390100055340", "с. Вербородинці", 7, 400, 2600.0),
    ("UA68040390480061964", "с. Пашківці", 7, 350, 2100.0),
    ("UA68040390140039734", "с. Гнатки", 5, 300, 1800.0),
    ("UA68040390240069418", "с. Загірне", 4, 220, 1200.0),
]


def _weekly_payload() -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(
        (FIXTURES / "stats-weekly-2026-W51.json").read_text(encoding="utf-8")
    )
    return payload


def _november_partial_payload() -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(
        (FIXTURES / "stats-monthly-2026-11.json").read_text(encoding="utf-8")
    )
    return payload


def _month_payload(month: str) -> dict[str, Any]:
    """Build a complete, schema-valid calendar month from a compact spec."""
    weekly = _weekly_payload()
    year, month_number = (int(part) for part in month.split("-"))
    days_count = calendar.monthrange(year, month_number)[1]
    spec = _MONTH_SPECS[month]
    dates = [f"{year:04d}-{month_number:02d}-{day:02d}" for day in range(1, days_count + 1)]
    week_rows: list[dict[str, Any]] = []
    for start_text, end_text, combined, gpv in spec["weeks"]:
        fragment_days = (date.fromisoformat(end_text) - date.fromisoformat(start_text)).days + 1
        week_rows.append(
            {
                "from": start_text,
                "to": end_text,
                "covered_days": fragment_days,
                "expected_days": fragment_days,
                "coverage": "complete",
                "combined_avg_daily_hours_per_affected_house": combined,
                "gpv_avg_daily_outage_hours": gpv,
            }
        )
    gpv_values: list[float] = list(spec["gpv_days"])
    gpv_avg = round(sum(gpv_values) / len(gpv_values), 1)
    avg_daily = 7.5
    avg_hours = round(avg_daily * days_count, 1)
    emergency_peak = f"{year:04d}-{month_number:02d}-17"
    planned_peak = f"{year:04d}-{month_number:02d}-19"
    emergency_days = []
    planned_days = []
    for index, day in enumerate(dates):
        emergency_houses = 120 + (index * 37) % 400
        emergency_avg = 3.0 + (index % 5) * 0.4
        emergency_days.append(
            {
                "date": day,
                "data_available": True,
                "events_count": 2 + index % 4,
                "unique_houses": emergency_houses,
                "avg_hours_per_house": round(emergency_avg, 1),
                "total_house_hours": round(emergency_houses * emergency_avg, 1),
            }
        )
        planned_houses = 80 + (index * 29) % 320
        planned_avg = 11.0 + (index % 4) * 0.9
        planned_days.append(
            {
                "date": day,
                "data_available": True,
                "events_count": 2 + index % 3,
                "unique_houses": planned_houses,
                "avg_hours_per_house": round(planned_avg, 1),
                "total_house_hours": round(planned_houses * planned_avg, 1),
            }
        )
    by_okruh = []
    for row in weekly["combined"]["by_okruh"]:
        okrug_avg = round(float(row["avg_hours_per_house"]) * days_count / 7, 1)
        by_okruh.append(
            {
                "okruh_id": row["okruh_id"],
                "okruh_name": row["okruh_name"],
                "total_houses": row["total_houses"],
                "affected_houses": row["affected_houses"],
                "affected_addresses_pct": row["affected_addresses_pct"],
                "total_house_hours": round(row["affected_houses"] * okrug_avg, 1),
                "avg_hours_per_house": okrug_avg,
            }
        )
    return {
        "schema_version": "1.0",
        "community_id": "UA68040390000011141",
        "month": month,
        "period": {
            "from": dates[0],
            "to": dates[-1],
            "covered_days": days_count,
            "expected_days": days_count,
            "missing_days": [],
            "recompute_frozen": True,
        },
        "generated_at": "2027-01-01T09:00:00+02:00",
        "finalized_at": "2027-01-01T09:00:00+02:00",
        "revision": 1,
        "status": "ok",
        "weeks": week_rows,
        "emergency": {
            "data_available": True,
            "coverage": "complete",
            "events_count": 92,
            "canceled_count": 0,
            "affected_settlements": 21,
            "unique_houses_month": 5000,
            "house_outage_occurrences": 7300,
            "total_house_hours": 21000.0,
            "avg_hours_per_affected_house": 4.2,
            "open_ended_events_count": 0,
            "estimated_open_ended_house_hours": 0,
            "affected_addresses_pct": round(5000 / TOTAL_REGISTRY * 100, 1),
            "telemetry_issues_count": 0,
            "peak_day": {
                "date": emergency_peak,
                "unique_houses": 1450,
                "total_house_hours": 6815.0,
            },
            "top_settlements": [
                {
                    "settlement_id": sid,
                    "settlement": name,
                    "events_count": events,
                    "unique_houses_month": houses,
                    "total_house_hours": hours,
                }
                for sid, name, events, houses, hours in _EMERGENCY_SETTLEMENTS
            ],
            "days": emergency_days,
            "summary_text": SENTINEL,
        },
        "planned": {
            "data_available": True,
            "coverage": "state_at_rollover",
            "events_count": 88,
            "canceled_count": 0,
            "affected_settlements": 12,
            "unique_houses_month": 3100,
            "house_outage_occurrences": 8200,
            "total_house_hours": 39600.0,
            "avg_hours_per_affected_house": 12.8,
            "open_ended_events_count": 0,
            "estimated_open_ended_house_hours": 0,
            "affected_addresses_pct": round(3100 / TOTAL_REGISTRY * 100, 1),
            "telemetry_issues_count": 0,
            "peak_day": {
                "date": planned_peak,
                "unique_houses": 1800,
                "total_house_hours": 13000.0,
            },
            "top_settlements": [
                {
                    "settlement_id": sid,
                    "settlement": name,
                    "events_count": events,
                    "unique_houses_month": houses,
                    "total_house_hours": hours,
                }
                for sid, name, events, houses, hours in _PLANNED_SETTLEMENTS
            ],
            "days": planned_days,
            "summary_text": SENTINEL,
        },
        "gpv": {
            "data_available": True,
            "coverage": "complete",
            "duration_semantics": "wall_clock_capsules_30m",
            "covered_days": days_count,
            "avg_daily_outage_hours": gpv_avg,
            "total_hours_by_subqueue": {
                key: round(gpv_avg * days_count * (0.92 + (index % 5) * 0.04), 1)
                for index, key in enumerate(weekly["gpv"]["total_hours_by_subqueue"])
            },
            "days": [
                {
                    "date": day,
                    "data_available": True,
                    "canceled": False,
                    "avg_outage_hours": value,
                }
                for day, value in zip(dates, gpv_values, strict=True)
            ],
            "affected_houses_month": TOTAL_REGISTRY,
            "total_house_hours": round(gpv_avg * TOTAL_REGISTRY * days_count, 1),
            "avg_hours_per_affected_house": round(gpv_avg * days_count, 1),
            "registry_reference_version": "2026-12-18",
            "telemetry_issues_count": 0,
            "summary_text": SENTINEL,
        },
        "combined": {
            "data_available": True,
            "coverage": "state_at_rollover",
            "total_registry_houses": TOTAL_REGISTRY,
            "affected_houses_month": TOTAL_REGISTRY,
            "affected_addresses_pct": 100.0,
            "total_house_hours": round(avg_hours * TOTAL_REGISTRY, 1),
            "avg_hours_per_affected_house": avg_hours,
            "avg_daily_hours_per_affected_house": avg_daily,
            "overlap_house_hours": 21500.0,
            "unmatched_event_houses": 26,
            "registry_reference_version": "2026-12-18",
            "by_okruh": by_okruh,
            "unmatched_by_street": [],
            "summary_text": SENTINEL,
        },
    }


def _december_payload() -> dict[str, Any]:
    return _month_payload(DECEMBER)


def _visible_text(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text))


# ---------------------------------------------------------------------------
# Ukrainian formatting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0"),
        (7, "7"),
        (999, "999"),
        (1000, "1 000"),
        (4436, "4 436"),
        (14884, "14 884"),
        (1234567, "1 234 567"),
    ],
)
def test_format_int_uses_space_thousands_separator(value: int, expected: str) -> None:
    assert format_int(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.0, "0,0"),
        (7.5, "7,5"),
        (13.3, "13,3"),
        (52.5, "52,5"),
        (17337.1, "17 337,1"),
        (782151.2, "782 151,2"),
        (1234567.89, "1 234 567,9"),
        (7.65, "7,7"),
        (0.04, "0,0"),
    ],
)
def test_format_decimal_uses_comma_and_space_separator(value: float, expected: str) -> None:
    assert format_decimal(value) == expected


def test_format_pct_and_plural_forms() -> None:
    assert format_pct(29.4) == "29,4"
    assert format_pct(100.0) == "100,0"
    assert plural_events(1) == "1 подія"
    assert plural_events(2) == "2 події"
    assert plural_events(4) == "4 події"
    assert plural_events(5) == "5 подій"
    assert plural_events(11) == "11 подій"
    assert plural_events(21) == "21 подія"
    assert plural_events(34) == "34 події"
    assert plural_events(35) == "35 подій"
    assert plural_events(92) == "92 події"
    assert plural_events(111) == "111 подій"
    assert plural_houses(1) == "1 будинок"
    assert plural_houses(2) == "2 будинки"
    assert plural_houses(5) == "5 будинків"
    assert plural_houses(2351) == "2 351 будинок"
    assert plural_houses(4436) == "4 436 будинків"
    assert plural_days(1) == "1 доба"
    assert plural_days(2) == "2 доби"
    assert plural_days(4) == "4 доби"
    assert plural_days(5) == "5 діб"
    assert plural_days(6) == "6 діб"
    assert plural_days(7) == "7 діб"
    assert plural_days(21) == "21 доба"
    assert plural_days(31) == "31 доба"
    assert plural_days(32) == "32 доби"


def test_genitive_period_labels_and_short_weekdays() -> None:
    assert period_label("weekly", "2026-W51") == "14–20 грудня 2026"
    assert period_label("weekly", "2026-W49") == "30 листопада – 6 грудня 2026"
    assert period_label("weekly", "2026-W53") == "28 грудня 2026 – 3 січня 2027"
    assert period_label("monthly", "2026-12") == "грудень 2026"
    assert period_label("monthly", "2027-01") == "січень 2027"
    assert range_label(date(2026, 12, 14), date(2026, 12, 20)) == "14–20 грудня"
    assert range_label(date(2026, 12, 1), date(2026, 12, 6), include_month=False) == "1–6"
    assert range_label(date(2026, 12, 31), date(2026, 12, 31)) == "31 грудня"
    assert range_label(date(2026, 12, 31), date(2026, 12, 31), include_month=False) == "31"
    assert [weekday_label(date(2026, 12, day)) for day in range(14, 21)] == [
        "Пн",
        "Вт",
        "Ср",
        "Чт",
        "Пт",
        "Сб",
        "Нд",
    ]
    with pytest.raises(ValueError, match="invalid ISO week"):
        period_label("weekly", "2026-W99")
    with pytest.raises(ValueError, match="invalid calendar month"):
        period_label("monthly", "2026-13")
    with pytest.raises(ValueError, match="kind"):
        period_label("yearly", "2026-W51")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Weekly texts (real W51 fixture)
# ---------------------------------------------------------------------------


def test_weekly_texts_are_ukrainian_and_structurally_complete() -> None:
    payload = _weekly_payload()
    texts = build_digest_texts("weekly", WEEKLY_PERIOD, payload)
    assert isinstance(texts, DigestTexts)
    assert texts.title == "Світло за тиждень · 14–20 грудня 2026"

    first_line = texts.telegram_caption.splitlines()[0]
    assert first_line == (
        "<b>14–20 грудня 2026: у середньому 7,5 год на добу на зачеплений будинок</b>"
    )
    assert first_line.count("<b>") == first_line.count("</b>") == 1

    caption = texts.telegram_caption
    for fragment in (
        "Світло за тиждень — разом ГПВ, аварійні та планові знеструмлення",
        "52,5 год",
        "14 884 з 14 884 будинків (100,0 %)",
        "7,2 год/добу",
        "максимум — 17 грудня (13,3 год/добу)",
        "35 подій",
        "4 436 будинків",
        "29,4 % громади",
        "3,9 год",
        "пік — 16 грудня",
        "34 події",
        "2 351 будинок",
        "15,6 % громади",
        "12,9 год",
        "пік — 19 грудня",
        "Радковецький старостинський округ",
        "66,5 год",
        "Джерело: аналітика SvitloSk.",
        APP_URL,
    ):
        assert fragment in caption, fragment
    assert "SENTINEL" not in caption
    assert "PARSER_SUMMARY" not in caption
    assert "журнал знеструмлень" not in caption.lower()


def test_weekly_telegram_caption_is_html_and_within_visible_limit() -> None:
    texts = build_digest_texts("weekly", WEEKLY_PERIOD, _weekly_payload())
    caption = texts.telegram_caption
    assert visible_len(caption) <= TELEGRAM_CAPTION_LIMIT == 1024
    assert 500 <= visible_len(caption) <= 900
    assert visible_len(caption) == len(_visible_text(caption))
    assert visible_len(caption) < len(caption)  # HTML markup is not counted
    assert caption.count("<b>") == caption.count("</b>") > 0
    bullets = [line for line in caption.splitlines() if line.startswith("• ")]
    assert len(bullets) >= 4
    assert all(visible_len(line) < TELEGRAM_CAPTION_LIMIT for line in caption.splitlines())
    # Decimal comma and space thousands separators everywhere, never 52.5 / 14,884.
    assert re.search(r"\d+\.\d+", caption) is None
    assert "52.5" not in caption and "14,884" not in caption


def test_weekly_facebook_text_is_longer_with_methodology_and_top_settlements() -> None:
    texts = build_digest_texts("weekly", WEEKLY_PERIOD, _weekly_payload())
    facebook = texts.facebook_text
    assert len(facebook) > len(texts.telegram_caption)
    assert len(facebook) > 1200
    assert "<b>" not in facebook and "</b>" not in facebook
    for fragment in (
        "Світло за тиждень · 14–20 грудня 2026",
        "У середньому 7,5 год на добу на зачеплений будинок",
        "52,5 год",
        "Що сталося",
        "Як рахували",
        "Накладення аварійних на ГПВ виключено, щоб не рахувати двічі",
        "взаємний перетин — 17 366,1 год",
        "Найважчі округи",
        "1. Радковецький старостинський округ — 66,5 год",
        "Найбільше годин без світла серед населених пунктів",
        "м. Старокостянтинів — 4 813,0 год",
        "с. Демківці — 1 845,3 год",
        "с. Жабче — 1 702,0 год",
        "с. Малий Чернятин — 2 218,0 год",
        "ураховано 7 з 7 діб",
        "Джерело: аналітика SvitloSk · повнота даних 7/7 діб.",
        APP_URL,
    ):
        assert fragment in facebook, fragment
    assert re.search(r"\d+\.\d+", facebook) is None
    assert "PARSER_SUMMARY" not in facebook


# ---------------------------------------------------------------------------
# Monthly texts (full December 2026 and 4/6-fragment months)
# ---------------------------------------------------------------------------


def test_full_december_2026_payload_is_schema_valid_and_passes_the_gate() -> None:
    payload = _december_payload()
    assert SchemaValidator().validate_parser("stats-monthly.schema.json", payload) == []
    assert validate_stats_payload("monthly", DECEMBER, payload) == []
    assert SchemaValidator().validate_parser("stats-weekly.schema.json", _weekly_payload()) == []
    assert validate_stats_payload("weekly", WEEKLY_PERIOD, _weekly_payload()) == []


def test_monthly_texts_for_full_december_2026() -> None:
    payload = _december_payload()
    texts = build_digest_texts("monthly", DECEMBER, payload)
    assert texts.title == "Світло за грудень 2026"
    first_line = texts.telegram_caption.splitlines()[0]
    assert first_line == ("<b>Грудень 2026: у середньому 7,5 год на добу на зачеплений будинок</b>")
    caption = texts.telegram_caption
    for fragment in (
        "Світло за місяць — разом ГПВ, аварійні та планові знеструмлення",
        "232,5 год",
        "14 884 з 14 884 будинків (100,0 %)",
        "7,2 год/добу",
        "максимум — 17 грудня (13,3 год/добу)",
        "найважчий тиждень — 21–27 грудня (8,8 год/добу)",
        "92 події",
        "5 000 будинків",
        "33,6 % громади",
        "4,2 год",
        "пік — 17 грудня",
        "88 подій",
        "3 100 будинків",
        "20,8 % громади",
        "12,8 год",
        "пік — 19 грудня",
        "294,5 год",
    ):
        assert fragment in caption, fragment
    assert visible_len(caption) <= TELEGRAM_CAPTION_LIMIT
    assert 500 <= visible_len(caption) <= 900
    assert re.search(r"\d+\.\d+", caption) is None
    assert "PARSER_SUMMARY" not in caption

    facebook = texts.facebook_text
    assert len(facebook) > len(caption)
    for fragment in (
        "Тижневі фрагменти місяця",
        "1–6 грудня (6 діб): 6,8 год/добу на будинок; ГПВ — 6,4 год/добу.",
        "7–13 грудня (7 діб): 8,2 год/добу на будинок; ГПВ — 7,9 год/добу.",
        "14–20 грудня (7 діб): 7,5 год/добу на будинок; ГПВ — 7,2 год/добу.",
        "21–27 грудня (7 діб): 8,8 год/добу на будинок; ГПВ — 8,5 год/добу.",
        "28–31 грудня (4 доби): 5,1 год/добу на будинок; ГПВ — 4,8 год/добу.",
        "Накладення аварійних на ГПВ виключено, щоб не рахувати двічі",
        "взаємний перетин — 21 500,0 год",
        "ураховано 31 з 31 діб",
        "Місяць — календарний період; тижневі фрагменти — його обрізані частини",
        "м. Старокостянтинів — 9 000,0 год",
        "м. Старокостянтинів — 23 800,0 год",
        "Джерело: аналітика SvitloSk · повнота даних 31/31 діб.",
        APP_URL,
    ):
        assert fragment in facebook, fragment
    assert "PARSER_SUMMARY" not in facebook


def test_extract_digest_data_keeps_the_structural_bar_values() -> None:
    weekly = extract_digest_data("weekly", WEEKLY_PERIOD, _weekly_payload())
    assert weekly.avg_daily_hours == pytest.approx(7.5)
    assert weekly.avg_hours_per_house == pytest.approx(52.5)
    assert weekly.avg_daily_hours == pytest.approx(weekly.avg_hours_per_house / 7)
    assert [day.avg_outage_hours for day in weekly.gpv_days] == [
        2.8,
        4.2,
        10.0,
        13.3,
        10.6,
        4.7,
        4.7,
    ]
    assert len(weekly.gpv_days) == 7
    assert weekly.gpv_peak_day == date(2026, 12, 17)
    assert weekly.gpv_peak_hours == pytest.approx(13.3)
    assert weekly.week_bars == ()
    assert weekly.heaviest_week is None
    assert [okrug.name for okrug in weekly.okrugs[:3]] == [
        "Радковецький старостинський округ",
        "Великомацевицький старостинський округ",
        "Огіївський старостинський округ",
    ]
    assert weekly.overlap_house_hours == pytest.approx(17366.1)
    assert weekly.emergency.events_count == 35
    assert weekly.emergency.unique_houses == 4436
    assert weekly.planned.unique_houses == 2351

    monthly = extract_digest_data("monthly", DECEMBER, _december_payload())
    assert monthly.avg_daily_hours == pytest.approx(7.5)
    assert monthly.avg_hours_per_house == pytest.approx(232.5)
    assert [week.days for week in monthly.week_bars] == [6, 7, 7, 7, 4]
    assert [week.avg_daily_hours for week in monthly.week_bars] == [6.8, 8.2, 7.5, 8.8, 5.1]
    assert monthly.week_bars[0].start == date(2026, 12, 1)
    assert monthly.week_bars[-1].end == date(2026, 12, 31)
    assert monthly.heaviest_week is not None
    assert monthly.heaviest_week.start == date(2026, 12, 21)
    assert monthly.heaviest_week.avg_daily_hours == pytest.approx(8.8)
    assert monthly.gpv_peak_day == date(2026, 12, 17)
    assert len(monthly.gpv_days) == 31
    assert monthly.avg_daily_hours == pytest.approx(monthly.avg_hours_per_house / 31)


@pytest.mark.parametrize(("month", "expected_bars"), [("2027-02", 4), ("2027-08", 6)])
def test_monthly_supports_four_to_six_week_fragments(month: str, expected_bars: int) -> None:
    payload = _month_payload(month)
    assert SchemaValidator().validate_parser("stats-monthly.schema.json", payload) == []
    assert validate_stats_payload("monthly", month, payload) == []
    data = extract_digest_data("monthly", month, payload)
    assert 4 <= len(data.week_bars) <= 6
    assert len(data.week_bars) == expected_bars
    texts = build_digest_texts("monthly", month, payload)
    assert visible_len(texts.telegram_caption) <= TELEGRAM_CAPTION_LIMIT
    assert texts.title.startswith("Світло за ")
    # Every fragment contributes a Facebook line and a captioned range label.
    for week in data.week_bars:
        assert range_label(week.start, week.end) in texts.facebook_text


def test_texts_ignore_parser_summary_text() -> None:
    weekly = _weekly_payload()
    baseline_weekly = build_digest_texts("weekly", WEEKLY_PERIOD, weekly)
    changed_weekly = copy.deepcopy(weekly)
    for section in ("emergency", "planned", "gpv", "combined"):
        changed_weekly[section]["summary_text"] = "ІНШИЙ ТЕКСТ, ЯКИЙ НЕ МОЖНА ВИКОРИСТОВУВАТИ"
        assert changed_weekly[section]["summary_text"] != weekly[section]["summary_text"]
    assert build_digest_texts("weekly", WEEKLY_PERIOD, changed_weekly) == baseline_weekly

    monthly = _december_payload()
    baseline_monthly = build_digest_texts("monthly", DECEMBER, monthly)
    changed_monthly = copy.deepcopy(monthly)
    for section in ("emergency", "planned", "gpv", "combined"):
        changed_monthly[section]["summary_text"] = "ІНШИЙ ТЕКСТ, ЯКИЙ НЕ МОЖНА ВИКОРИСТОВУВАТИ"
    assert build_digest_texts("monthly", DECEMBER, changed_monthly) == baseline_monthly
    stripped_monthly = copy.deepcopy(monthly)
    for section in ("emergency", "planned", "gpv", "combined"):
        stripped_monthly[section].pop("summary_text", None)
    assert build_digest_texts("monthly", DECEMBER, stripped_monthly) == baseline_monthly


# ---------------------------------------------------------------------------
# Fail-closed validation (INV-STATS-003)
# ---------------------------------------------------------------------------


def _set_weekly_status(value: str) -> Callable[[], dict[str, Any]]:
    def build() -> dict[str, Any]:
        payload = _weekly_payload()
        payload["status"] = value
        return payload

    return build


def _weekly_short_coverage() -> dict[str, Any]:
    payload = _weekly_payload()
    payload["period"]["covered_days"] = 6
    payload["period"]["missing_days"] = ["2026-12-20"]
    return payload


def _weekly_missing_days_not_empty() -> dict[str, Any]:
    payload = _weekly_payload()
    payload["period"]["missing_days"] = ["2026-12-20"]
    return payload


def _weekly_six_gpv_days() -> dict[str, Any]:
    payload = _weekly_payload()
    payload["gpv"]["days"] = payload["gpv"]["days"][:6]
    return payload


def _weekly_inconsistent_average() -> dict[str, Any]:
    payload = _weekly_payload()
    payload["emergency"]["avg_hours_per_affected_house"] = 99.0
    return payload


def _weekly_without_combined() -> dict[str, Any]:
    payload = _weekly_payload()
    del payload["combined"]
    return payload


def _december_waiting() -> dict[str, Any]:
    payload = _december_payload()
    payload["status"] = "waiting"
    payload["period"]["covered_days"] = 30
    payload["period"]["missing_days"] = ["2026-12-31"]
    return payload


def _december_short_coverage() -> dict[str, Any]:
    payload = _december_payload()
    payload["period"]["covered_days"] = 30
    payload["period"]["missing_days"] = ["2026-12-31"]
    return payload


def _december_partial_fragment() -> dict[str, Any]:
    payload = _december_payload()
    fragment = payload["weeks"][1]
    fragment["coverage"] = "partial"
    fragment["covered_days"] = 4
    return payload


def _december_without_last_fragments() -> dict[str, Any]:
    payload = _december_payload()
    payload["weeks"] = payload["weeks"][:3]
    return payload


@pytest.mark.parametrize(
    ("builder", "match"),
    [
        (_set_weekly_status("waiting"), "status"),
        (_set_weekly_status("error"), "status"),
        (_weekly_short_coverage, "not complete"),
        (_weekly_missing_days_not_empty, "not complete"),
        (_weekly_six_gpv_days, "GPV"),
        (_weekly_inconsistent_average, "not publishable"),
        (_weekly_without_combined, "not publishable"),
    ],
)
def test_partial_or_invalid_weekly_payloads_raise_value_error(
    builder: Callable[[], dict[str, Any]], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        build_digest_texts("weekly", WEEKLY_PERIOD, builder())


@pytest.mark.parametrize(
    ("builder", "period", "match"),
    [
        (_november_partial_payload, "2026-11", "not complete"),
        (_december_waiting, DECEMBER, "status"),
        (_december_short_coverage, DECEMBER, "not complete"),
        (_december_partial_fragment, DECEMBER, "not publishable"),
        (_december_without_last_fragments, DECEMBER, "not publishable"),
    ],
)
def test_partial_or_invalid_monthly_payloads_raise_value_error(
    builder: Callable[[], dict[str, Any]], period: str, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        build_digest_texts("monthly", period, builder())


def test_invalid_period_kind_and_payload_shape_raise_value_error() -> None:
    weekly = _weekly_payload()
    with pytest.raises(ValueError, match="not publishable"):
        build_digest_texts("weekly", "2026-W50", weekly)  # payload period does not match
    with pytest.raises(ValueError, match="invalid ISO week"):
        build_digest_texts("weekly", "2026-W99", weekly)
    with pytest.raises(ValueError, match="kind"):
        build_digest_texts("yearly", WEEKLY_PERIOD, weekly)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="object"):
        build_digest_texts("weekly", WEEKLY_PERIOD, ["not", "a", "mapping"])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="object"):
        build_digest_texts("monthly", DECEMBER, None)  # type: ignore[arg-type]


def test_weekly_payload_with_one_unavailable_gpv_day_is_still_renderable() -> None:
    """A complete week may have a single GPV day without data: show it as '—', not 0."""
    payload = _weekly_payload()
    payload["gpv"]["days"][0]["data_available"] = False
    payload["gpv"]["days"][0]["avg_outage_hours"] = None
    data = extract_digest_data("weekly", WEEKLY_PERIOD, payload)
    assert data.gpv_days[0].avg_outage_hours is None
    assert data.gpv_peak_day == date(2026, 12, 17)
    texts = build_digest_texts("weekly", WEEKLY_PERIOD, payload)
    assert visible_len(texts.telegram_caption) <= TELEGRAM_CAPTION_LIMIT
    assert "максимум — 17 грудня (13,3 год/добу)" in texts.telegram_caption
    assert "ГПВ: <b>7,2 год/добу</b>" in texts.telegram_caption


# ---------------------------------------------------------------------------
# Catalog, determinism and code hygiene
# ---------------------------------------------------------------------------


def test_catalog_and_design_supply_all_visible_strings() -> None:
    catalog = load_catalog("uk")
    for key in (
        "stats_digest.telegram.headline",
        "stats_digest.telegram.emergency",
        "stats_digest.facebook.methodology_combined",
        "stats_digest.card.community",
        "stats_digest.card.hero.footnote",
        "stats_digest.plural.events",
        "stats_digest.months_genitive",
        "stats_digest.months_nominative",
        "stats_digest.weekdays_short",
    ):
        assert key in catalog, key
    assert msg("stats_digest.card.community") == "Старокостянтинівська громада"
    assert load_qr_url() == APP_URL
    assert (
        APP_URL in build_digest_texts("weekly", WEEKLY_PERIOD, _weekly_payload()).telegram_caption
    )


def test_no_cyrillic_string_literals_in_digest_modules() -> None:
    cyrillic = re.compile(r"[А-Яа-яІіЇїЄєҐґ]")
    offenders: list[str] = []
    for relative in (
        "src/publisher/stats_digest_materials.py",
        "src/publisher/graphics/stats_digest.py",
        "src/publisher/graphics/stats_digest_facebook.py",
    ):
        tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
        docstrings: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                first = node.body[0] if node.body else None
                if (
                    isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)
                ):
                    docstrings.add(id(first.value))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
                and cyrillic.search(node.value)
            ):
                offenders.append(f"{relative}:{node.lineno}: {node.value[:60]!r}")
    assert offenders == []


def test_digest_texts_is_frozen_and_build_is_deterministic() -> None:
    payload = _weekly_payload()
    first = build_digest_texts("weekly", WEEKLY_PERIOD, payload)
    second = build_digest_texts("weekly", WEEKLY_PERIOD, copy.deepcopy(payload))
    assert first == second
    assert [field.name for field in dataclasses.fields(DigestTexts)] == [
        "title",
        "telegram_caption",
        "facebook_text",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.title = "changed"  # type: ignore[misc]
    monthly_first = build_digest_texts("monthly", DECEMBER, _december_payload())
    monthly_second = build_digest_texts("monthly", DECEMBER, _december_payload())
    assert monthly_first == monthly_second
    assert monthly_first != first


# ---------------------------------------------------------------------------
# Weekly Telegram 4-post series (Variant C2)
# ---------------------------------------------------------------------------


def test_format_duration_uk_variants() -> None:
    from publisher.stats_digest_materials import format_duration_uk

    assert format_duration_uk(0.0) == "0 хв"
    assert format_duration_uk(0.7) == "42 хв"
    assert format_duration_uk(7.5) == "7 год 30 хв"
    assert format_duration_uk(52.0) == "52 год"
    assert format_duration_uk(3.9) == "3 год 54 хв"
    assert format_duration_uk(66.5) == "66 год 30 хв"


def test_weekly_telegram_4post_series_w51_content_and_limits() -> None:
    from publisher.stats_digest_materials import build_weekly_telegram_posts

    payload = _weekly_payload()
    posts = build_weekly_telegram_posts(WEEKLY_PERIOD, payload)
    assert [post.slot for post in posts] == ["summary", "gpv", "outages", "okrugs"]
    for post in posts:
        assert visible_len(post.caption) <= TELEGRAM_CAPTION_LIMIT
        assert "2️⃣" not in post.caption
        assert "3️⃣" not in post.caption
        assert "4️⃣" not in post.caption
        assert "будинко-год" not in post.caption.lower()

    summary, gpv, outages, okrugs = (post.caption for post in posts)
    for caption in (summary, gpv, outages, okrugs):
        assert "гпв" not in caption.lower()

    # Post 1: summary (Variant A overlap wording)
    assert "7 год 30 хв на добу" in summary
    assert "52 год 30 хв за тиждень" in summary
    assert "<blockquote>" in summary
    assert "Хмельницькобленерго" in summary
    assert "якщо різні відключення збігалися в часі, ці години враховано один раз" in summary
    assert "2. графік погодинних відключень" in summary
    assert "3. аварійні та планові відключення" in summary
    assert "4. округи з найбільшими відключеннями" in summary

    # Post 2: gpv (Variant M1 exact sum=14920 > 14884)
    assert "фактичн" not in gpv.lower()
    assert "Хмельницькобленерго" in gpv
    assert "3.2" in gpv and "41 год" in gpv and "1 120 будинків" in gpv
    assert "6.1" in gpv and "59 год" in gpv and "1 340 будинків" in gpv
    assert "17 грудня" in gpv and "10" in gpv and "16 год" in gpv
    assert "сума по 12 підчергах (14 920)" in gpv
    assert "(14 884)" in gpv
    assert "<blockquote>" in gpv

    # Post 3: outages (top-4 settlements with events count)
    assert "топ-4 н.п." in outages
    assert "м. Старокостянтинів (7 подій)" in outages
    assert "с. Пашківці (4 події)" in outages
    assert "<blockquote>" in outages

    # Post 4: okrugs (city_center not in top-3 -> T2 context; lightest + diff; NO app link)
    assert "м. Старокостянтинів" in okrugs
    assert "6 277 будинків" in okrugs
    assert "52 год" in okrugs
    assert "7 год 26 хв на добу" in okrugs
    assert "Самчиківський старостинський округ" in okrugs
    assert "47 год 30 хв" in okrugs
    assert "різниця з найважчим округом — <b>19 год</b>" in okrugs
    assert APP_URL not in okrugs
    assert "http" not in okrugs


def test_weekly_telegram_series_frozen_pre13_archive_without_optional_keys() -> None:
    from publisher.stats_digest_materials import build_weekly_telegram_posts

    frozen = _weekly_payload()
    frozen["gpv"].pop("houses_by_subqueue", None)
    for day_row in frozen["gpv"]["days"]:
        day_row.pop("hours_by_subqueue", None)
    posts = build_weekly_telegram_posts(WEEKLY_PERIOD, frozen)
    gpv = posts[1].caption
    assert "3.2" in gpv and "6.1" in gpv
    assert "двох або більше підчерг" not in gpv
    assert "будинків)" not in gpv
    assert "у середньому <b>13 год 18 хв</b> на будинок" in gpv


def test_weekly_telegram_series_ties_and_no_multi_subqueue_note_when_sum_equals_total() -> None:
    from publisher.stats_digest_materials import build_weekly_telegram_posts

    payload = _weekly_payload()
    payload["gpv"]["total_hours_by_subqueue"]["2.2"] = 41.0
    payload["gpv"]["total_hours_by_subqueue"]["1.2"] = 59.0
    payload["gpv"]["days"][0]["hours_by_subqueue"]["2.2"] -= 1.0
    payload["gpv"]["days"][0]["hours_by_subqueue"]["1.2"] += 1.0
    # Equal sum (no multi-subqueue houses) -> note must NOT appear.
    base = 14884 // 12
    rem = 14884 - base * 12
    payload["gpv"]["houses_by_subqueue"] = {
        sq: base + (1 if idx < rem else 0)
        for idx, sq in enumerate(payload["gpv"]["total_hours_by_subqueue"])
    }
    posts = build_weekly_telegram_posts(WEEKLY_PERIOD, payload)
    gpv = posts[1].caption
    assert "підчерги <b>2.2 і 3.2</b>" in gpv
    assert "підчерги <b>1.2 і 6.1</b>" in gpv
    assert "двох або більше підчерг" not in gpv


def test_weekly_telegram_series_city_center_in_top3_not_duplicated() -> None:
    from publisher.stats_digest_materials import build_weekly_telegram_posts

    payload = _weekly_payload()
    city = next(row for row in payload["combined"]["by_okruh"] if row["okruh_id"] == "city_center")
    city["avg_hours_per_house"] = 99.0
    city["total_house_hours"] = round(city["affected_houses"] * 99.0, 1)
    payload["combined"]["total_house_hours"] = sum(
        row["total_house_hours"] for row in payload["combined"]["by_okruh"]
    )
    total_affected = payload["combined"]["affected_houses_week"]
    payload["combined"]["avg_hours_per_affected_house"] = round(
        payload["combined"]["total_house_hours"] / total_affected, 1
    )
    okrugs = build_weekly_telegram_posts(WEEKLY_PERIOD, payload)[3].caption
    assert okrugs.count("м. Старокостянтинів") == 2  # once in lead, once in city bullet
    assert "99 год" in okrugs
    assert "Самчиківський старостинський округ" in okrugs


def test_weekly_telegram_series_zero_week_all_4_posts() -> None:
    from publisher.stats_digest_materials import build_weekly_telegram_posts

    payload = _weekly_payload()
    payload["emergency"]["events_count"] = 0
    payload["emergency"]["affected_settlements"] = 0
    payload["emergency"]["unique_houses_week"] = 0
    payload["emergency"]["affected_addresses_pct"] = 0.0
    payload["emergency"]["total_house_hours"] = 0.0
    payload["emergency"]["avg_hours_per_affected_house"] = 0.0
    payload["emergency"]["peak_day"] = None
    payload["emergency"]["top_settlements"] = []
    payload["planned"]["events_count"] = 0
    payload["planned"]["affected_settlements"] = 0
    payload["planned"]["unique_houses_week"] = 0
    payload["planned"]["affected_addresses_pct"] = 0.0
    payload["planned"]["total_house_hours"] = 0.0
    payload["planned"]["avg_hours_per_affected_house"] = 0.0
    payload["planned"]["peak_day"] = None
    payload["planned"]["top_settlements"] = []
    payload["gpv"]["avg_daily_outage_hours"] = 0.0
    payload["gpv"]["avg_hours_per_affected_house"] = 0.0
    payload["gpv"]["total_house_hours"] = 0.0
    payload["gpv"]["total_hours_by_subqueue"] = {
        sq: 0.0 for sq in payload["gpv"]["total_hours_by_subqueue"]
    }
    for day_row in payload["gpv"]["days"]:
        day_row["avg_outage_hours"] = 0.0
        day_row["hours_by_subqueue"] = {sq: 0.0 for sq in day_row["hours_by_subqueue"]}
    payload["combined"]["affected_houses_week"] = 0
    payload["combined"]["affected_addresses_pct"] = 0.0
    payload["combined"]["total_house_hours"] = 0.0
    payload["combined"]["avg_hours_per_affected_house"] = 0.0
    for row in payload["combined"]["by_okruh"]:
        row["affected_houses"] = 0
        row["affected_addresses_pct"] = 0.0
        row["total_house_hours"] = 0.0
        row["avg_hours_per_house"] = 0.0

    posts = build_weekly_telegram_posts(WEEKLY_PERIOD, payload)
    assert len(posts) == 4
    assert "відключень електроенергії не зафіксовано" in posts[0].caption
    assert "не застосовувався" in posts[1].caption
    assert "за тиждень не зафіксовано" in posts[2].caption
    assert "у жодному з округів громади" in posts[3].caption


# ---------------------------------------------------------------------------
# Weekly Facebook unified carousel text
# ---------------------------------------------------------------------------


def test_facebook_weekly_text_w51_plain_no_gpv_variant_a_and_m1() -> None:
    from publisher.stats_digest_materials import build_facebook_weekly_text

    text = build_facebook_weekly_text(WEEKLY_PERIOD, _weekly_payload())
    assert "<" not in text and ">" not in text
    assert "гпв" not in text.lower()
    assert "фактичн" not in text.lower()
    assert "будинко-год" not in text.lower()
    assert "2️⃣" not in text and "3️⃣" not in text and "4️⃣" not in text
    for fragment in (
        "Статистика електропостачання за тиждень · 14–20 грудня 2026",
        "Старокостянтинівська міська територіальна громада",
        "якщо різні відключення збігалися в часі, ці години враховано один раз",
        "Графік погодинних відключень (слайд 2):",
        "3.2 — 41 год за тиждень (1 120 будинків)",
        "6.1 — 59 год за тиждень (1 340 будинків; різниця — 18 год)",
        "17 грудня — від 10 до 16 год",
        "Аварійні та планові відключення (слайд 3):",
        "м. Старокостянтинів (7 подій)",
        "с. Пашківці (4 події)",
        "Округи громади (слайд 4):",
        "м. Старокостянтинів (6 277 будинків): 52 год за тиждень",
        "Самчиківський старостинський округ — 47 год 30 хв (різниця з найважчим округом — 19 год)",
        "сума по 12 підчергах (14 920) перевищує загальну кількість адрес у громаді (14 884)",
        "Джерело: аналітика SvitloSk",
        APP_URL,
    ):
        assert fragment in text, fragment


def test_facebook_weekly_text_frozen_archive_ties_and_zero_week() -> None:
    from publisher.stats_digest_materials import build_facebook_weekly_text

    # Frozen pre-1.3 archive: no M1 note, uses peak_avg fallback.
    frozen = _weekly_payload()
    frozen["gpv"].pop("houses_by_subqueue", None)
    for day_row in frozen["gpv"]["days"]:
        day_row.pop("hours_by_subqueue", None)
    frozen_text = build_facebook_weekly_text(WEEKLY_PERIOD, frozen)
    assert "двох або більше підчерг" not in frozen_text
    assert "у середньому 13 год 18 хв на будинок" in frozen_text
    assert "гпв" not in frozen_text.lower()

    # Ties + equal sum (no multi-subqueue note).
    ties = _weekly_payload()
    ties["gpv"]["total_hours_by_subqueue"]["2.2"] = 41.0
    ties["gpv"]["total_hours_by_subqueue"]["1.2"] = 59.0
    ties["gpv"]["days"][0]["hours_by_subqueue"]["2.2"] -= 1.0
    ties["gpv"]["days"][0]["hours_by_subqueue"]["1.2"] += 1.0
    base = 14884 // 12
    rem = 14884 - base * 12
    ties["gpv"]["houses_by_subqueue"] = {
        sq: base + (1 if idx < rem else 0)
        for idx, sq in enumerate(ties["gpv"]["total_hours_by_subqueue"])
    }
    ties_text = build_facebook_weekly_text(WEEKLY_PERIOD, ties)
    assert "підчерги 2.2 і 3.2" in ties_text
    assert "підчерги 1.2 і 6.1" in ties_text
    assert "двох або більше підчерг" not in ties_text

    # Zero week.
    zero = _weekly_payload()
    for sec in ("emergency", "planned"):
        zero[sec].update(
            events_count=0,
            affected_settlements=0,
            unique_houses_week=0,
            affected_addresses_pct=0.0,
            total_house_hours=0.0,
            avg_hours_per_affected_house=0.0,
            peak_day=None,
            top_settlements=[],
        )
    zero["gpv"].update(
        avg_daily_outage_hours=0.0,
        avg_hours_per_affected_house=0.0,
        total_house_hours=0.0,
        total_hours_by_subqueue={sq: 0.0 for sq in zero["gpv"]["total_hours_by_subqueue"]},
    )
    for day_row in zero["gpv"]["days"]:
        day_row["avg_outage_hours"] = 0.0
        day_row["hours_by_subqueue"] = {sq: 0.0 for sq in day_row["hours_by_subqueue"]}
    zero["combined"].update(
        affected_houses_week=0,
        affected_addresses_pct=0.0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
    )
    for row in zero["combined"]["by_okruh"]:
        row.update(
            affected_houses=0,
            affected_addresses_pct=0.0,
            total_house_hours=0.0,
            avg_hours_per_house=0.0,
        )
    zero_text = build_facebook_weekly_text(WEEKLY_PERIOD, zero)
    assert "відключень електроенергії не зафіксовано" in zero_text
    assert "не застосовувався" in zero_text
    assert "Аварійні: за тиждень не зафіксовано." in zero_text
    assert "Планові: за тиждень не зафіксовано." in zero_text
    assert "у жодному з округів громади" in zero_text


def test_weekly_telegram_gpv_overflow_splits_into_silent_followup_without_compression() -> None:
    from publisher.stats_digest_materials import TELEGRAM_TEXT_LIMIT, build_weekly_telegram_posts

    payload = _weekly_payload()
    # Force a 6-way tie for min (41 h) and 6-way tie for max (59 h) with large
    # distinct house counts so the combined single caption exceeds 1024 visible chars.
    keys = list(payload["gpv"]["total_hours_by_subqueue"].keys())
    min_keys, max_keys = keys[:6], keys[6:]
    for sq in min_keys:
        payload["gpv"]["total_hours_by_subqueue"][sq] = 41.0
    for sq in max_keys:
        payload["gpv"]["total_hours_by_subqueue"][sq] = 59.0
    for idx, day_row in enumerate(payload["gpv"]["days"]):
        for sq in min_keys:
            day_row["hours_by_subqueue"][sq] = 6.0 if idx < 6 else 5.0
        for sq in max_keys:
            day_row["hours_by_subqueue"][sq] = 9.0 if idx < 6 else 5.0
    payload["gpv"]["houses_by_subqueue"] = {sq: 1200 + idx * 17 for idx, sq in enumerate(keys)}
    # Keep avg_outage_hours aligned with day_row subqueue sums for quality gate.
    for day_row in payload["gpv"]["days"]:
        vals = list(day_row["hours_by_subqueue"].values())
        day_row["avg_outage_hours"] = round(sum(vals) / len(vals), 1)
    payload["gpv"]["avg_daily_outage_hours"] = round(
        sum(d["avg_outage_hours"] for d in payload["gpv"]["days"]) / 7, 1
    )

    posts = build_weekly_telegram_posts("2026-W47", _shift_for_november(payload))
    gpv_post = posts[1]
    assert visible_len(gpv_post.caption) <= TELEGRAM_CAPTION_LIMIT
    assert gpv_post.followup_text is not None
    assert visible_len(gpv_post.followup_text) <= TELEGRAM_TEXT_LIMIT
    # Photo caption has headline + lead only; follow-up carries EVERY detail verbatim.
    assert "Графік погодинних відключень · 16–22 листопада 2026" in gpv_post.caption
    assert "1.1" not in gpv_post.caption
    assert "<blockquote>" not in gpv_post.caption
    for sq in keys:
        assert sq in gpv_post.followup_text
    assert "1 200" in gpv_post.followup_text
    assert "сума по 12 підчергах" in gpv_post.followup_text
    assert "<blockquote>" in gpv_post.followup_text
    assert "гпв" not in gpv_post.caption.lower()
    assert "гпв" not in gpv_post.followup_text.lower()


def _shift_for_november(payload: dict[str, Any]) -> dict[str, Any]:
    from publisher.stats_digest import period_bounds

    base_start, _ = period_bounds("weekly", WEEKLY_PERIOD)
    target_start, _ = period_bounds("weekly", "2026-W47")
    delta = target_start - base_start

    def _shift(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: _shift(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_shift(v) for v in value]
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return (date.fromisoformat(value) + delta).isoformat()
        return value

    shifted: dict[str, Any] = _shift(payload)
    shifted["iso_week"] = "2026-W47"
    return shifted


def test_monthly_full_day_coverage_accepts_partial_week_fragments() -> None:
    payload = _december_payload()
    # All 31/31 calendar days are covered, even though some fragments carry
    # coverage="partial" (e.g. a day lacked GPV or had telemetry notices).
    payload["weeks"][1]["coverage"] = "partial"
    payload["weeks"][3]["coverage"] = "partial"

    data = extract_digest_data("monthly", DECEMBER, payload)
    assert len(data.week_bars) == len(payload["weeks"])
    texts = build_digest_texts("monthly", DECEMBER, payload)
    assert texts.title == "Світло за грудень 2026"
    assert texts.telegram_caption


def test_monthly_missing_week_fragment_coverage_is_rejected() -> None:
    payload = _december_payload()
    payload["weeks"][1]["coverage"] = "missing"
    with pytest.raises(ValueError, match="not publishable|not complete"):
        build_digest_texts("monthly", DECEMBER, payload)


def test_monthly_series_telegram_and_facebook_texts() -> None:
    payload = _december_payload()
    keys = [f"{i}.{j}" for i in range(1, 7) for j in range(1, 3)]
    payload["gpv"]["total_hours_by_subqueue"] = {
        sq: round(170.0 + idx * 2.5, 1) for idx, sq in enumerate(keys)
    }
    payload["gpv"]["houses_by_subqueue"] = {sq: 1300 + idx * 17 for idx, sq in enumerate(keys)}
    posts = build_monthly_telegram_posts(DECEMBER, payload)
    assert [p.slot for p in posts] == ["summary", "gpv", "outages", "okrugs"]
    for post in posts:
        assert visible_len(post.caption) <= TELEGRAM_CAPTION_LIMIT
        assert "гпв" not in post.caption.lower()
        if post.followup_text is not None:
            assert "гпв" not in post.followup_text.lower()
    assert "Грудень 2026" in posts[0].caption
    assert "за місяць" in posts[0].caption
    gpv_combined = posts[1].caption + "\n" + (posts[1].followup_text or "")
    assert "Найважчий тиждень:" in gpv_combined
    assert "сума по 12 підчергах" in gpv_combined

    fb_text = build_facebook_monthly_text(DECEMBER, payload)
    assert "Статистика електропостачання за місяць · грудень 2026" in fb_text
    assert "Найважчий тиждень:" in fb_text
    assert "гпв" not in fb_text.lower()
    assert "слайд 2" in fb_text and "слайд 3" in fb_text and "слайд 4" in fb_text


def test_monthly_series_zero_outages_month() -> None:
    payload = _december_payload()
    for sec in ("emergency", "planned"):
        payload[sec].update(
            events_count=0,
            canceled_count=0,
            affected_settlements=0,
            unique_houses_month=0,
            house_outage_occurrences=0,
            total_house_hours=0.0,
            avg_hours_per_affected_house=0.0,
            affected_addresses_pct=0.0,
            peak_day=None,
            top_settlements=[],
        )
    payload["gpv"].update(
        avg_daily_outage_hours=0.0,
        total_hours_by_subqueue={f"{i}.{j}": 0.0 for i in range(1, 7) for j in range(1, 3)},
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        affected_houses_month=0,
    )
    payload["gpv"]["days"] = []
    payload["combined"].update(
        affected_houses_month=0,
        affected_addresses_pct=0.0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        avg_daily_hours_per_affected_house=0.0,
        overlap_house_hours=0.0,
    )
    for row in payload["combined"]["by_okruh"]:
        row.update(
            affected_houses=0,
            affected_addresses_pct=0.0,
            total_house_hours=0.0,
            avg_hours_per_house=0.0,
        )
    posts = build_monthly_telegram_posts(DECEMBER, payload)
    assert "не зафіксовано" in posts[0].caption
    assert "не застосовувався" in posts[1].caption
    assert "за місяць не зафіксовано" in posts[2].caption
    assert "не зафіксовано" in posts[3].caption
    fb_text = build_facebook_monthly_text(DECEMBER, payload)
    assert "не зафіксовано" in fb_text and "не застосовувався" in fb_text
