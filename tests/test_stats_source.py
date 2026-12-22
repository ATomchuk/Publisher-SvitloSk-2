"""Stats-source contract tests for weekly/monthly digest inputs.

Traceability: REQ-STATS-001, INV-STATS-001
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from publisher.canonical import sha256_of_dataset
from publisher.errors import SourceUnavailable
from publisher.source import MANIFEST_PATH, USED_KEYS
from publisher.stats_source import StatsSource

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WEEKLY_PATH = "data/archive/stats/weekly/2026-W51.json"
WEEKLY_SHOWCASE_PATH = "data/stats/weekly.json"
MONTHLY_PATH = "data/archive/stats/monthly/2026-11.json"


class DictFetcher:
    """In-memory Fetcher that records every requested manifest path."""

    def __init__(self, documents: dict[str, Any]) -> None:
        self.documents = documents
        self.requested: list[str] = []

    def fetch_json(self, path: str) -> Any:
        self.requested.append(path)
        if path not in self.documents:
            raise SourceUnavailable(f"missing fixture {path}")
        return copy.deepcopy(self.documents[path])


def _load(name: str) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return payload


def _entry(payload: dict[str, Any], path: str, *, status: str | None = None) -> dict[str, Any]:
    return {
        "path": path,
        "schema_version": "1.0",
        "sha256": sha256_of_dataset(payload),
        "generated_at": "2026-12-22T15:00:00+02:00",
        "date": None,
        "status": status if status is not None else str(payload["status"]),
    }


def _manifest(datasets: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "data_contract": {"major": 1, "minor": 1},
        "generated_at": "2026-12-22T15:00:00+02:00",
        "datasets": datasets,
    }


def _source(
    documents: dict[str, Any],
    datasets: dict[str, dict[str, Any]],
) -> tuple[StatsSource, DictFetcher]:
    all_docs = dict(documents)
    all_docs[MANIFEST_PATH] = _manifest(datasets)
    fetcher = DictFetcher(all_docs)
    return StatsSource(fetcher), fetcher


def test_fetch_weekly_prefers_archive_and_verifies_sha() -> None:
    payload = _load("stats-weekly-2026-W51.json")
    source, fetcher = _source(
        {WEEKLY_PATH: payload, WEEKLY_SHOWCASE_PATH: payload},
        {
            "stats/weekly": _entry(payload, WEEKLY_SHOWCASE_PATH),
            "stats/weekly/2026-W51": _entry(payload, WEEKLY_PATH),
        },
    )

    result = source.fetch_weekly("2026-W51")

    assert result.integrity_ok
    assert result.error is None
    assert result.origin == "archive"
    assert result.manifest_key == "stats/weekly/2026-W51"
    assert result.payload is not None
    assert result.payload["iso_week"] == "2026-W51"
    assert result.sha256 == sha256_of_dataset(payload)
    assert fetcher.requested == [MANIFEST_PATH, WEEKLY_PATH]
    assert set(USED_KEYS) == {
        "emergency/today",
        "emergency/tomorrow",
        "planned/today",
        "planned/tomorrow",
        "gpv/today",
        "gpv/tomorrow",
    }


def test_fetch_weekly_falls_back_to_showcase_when_archive_entry_absent() -> None:
    payload = _load("stats-weekly-2026-W51.json")
    source, fetcher = _source(
        {WEEKLY_SHOWCASE_PATH: payload},
        {"stats/weekly": _entry(payload, WEEKLY_SHOWCASE_PATH)},
    )

    result = source.fetch_weekly("2026-W51")

    assert result.integrity_ok
    assert result.origin == "showcase"
    assert result.manifest_key == "stats/weekly"
    assert fetcher.requested == [MANIFEST_PATH, WEEKLY_SHOWCASE_PATH]


def test_bad_archive_never_falls_back_to_valid_showcase() -> None:
    good = _load("stats-weekly-2026-W51.json")
    bad = copy.deepcopy(good)
    bad["revision"] = 99
    source, fetcher = _source(
        {WEEKLY_PATH: bad, WEEKLY_SHOWCASE_PATH: good},
        {
            "stats/weekly": _entry(good, WEEKLY_SHOWCASE_PATH),
            "stats/weekly/2026-W51": _entry(good, WEEKLY_PATH),
        },
    )

    result = source.fetch_weekly("2026-W51")

    assert not result.integrity_ok
    assert result.error == "sha_mismatch"
    assert result.origin == "archive"
    assert fetcher.requested == [MANIFEST_PATH, WEEKLY_PATH]


def test_fetch_monthly_validates_schema_and_period_but_not_quality() -> None:
    payload = _load("stats-monthly-2026-11.json")
    source, _fetcher = _source(
        {MONTHLY_PATH: payload},
        {"stats/monthly/2026-11": _entry(payload, MONTHLY_PATH)},
    )

    result = source.fetch_monthly("2026-11")

    assert result.integrity_ok
    # The live November payload is partial (1/30); source verification only
    # proves that it is the authentic, schema-valid article.
    assert result.payload is not None
    assert result.payload["period"]["covered_days"] == 1
    assert result.payload["period"]["expected_days"] == 30
    assert result.origin == "archive"


def test_period_mismatch_is_rejected() -> None:
    w51 = _load("stats-weekly-2026-W51.json")
    w50_path = "data/archive/stats/weekly/2026-W50.json"
    source, _fetcher = _source(
        {w50_path: w51},
        {"stats/weekly/2026-W50": _entry(w51, w50_path)},
    )

    result = source.fetch_weekly("2026-W50")

    assert not result.integrity_ok
    assert result.error is not None and result.error.startswith("period_mismatch")


def test_status_mismatch_is_rejected() -> None:
    payload = _load("stats-weekly-2026-W51.json")
    source, _fetcher = _source(
        {WEEKLY_PATH: payload},
        {"stats/weekly/2026-W51": _entry(payload, WEEKLY_PATH, status="waiting")},
    )

    result = source.fetch_weekly("2026-W51")

    assert not result.integrity_ok
    assert result.error is not None and result.error.startswith("status_mismatch")


def test_path_mismatch_is_rejected() -> None:
    payload = _load("stats-weekly-2026-W51.json")
    source, fetcher = _source(
        {WEEKLY_SHOWCASE_PATH: payload},
        {"stats/weekly/2026-W51": _entry(payload, WEEKLY_SHOWCASE_PATH)},
    )

    result = source.fetch_weekly("2026-W51")

    assert not result.integrity_ok
    assert result.error is not None and result.error.startswith("path_mismatch")
    assert fetcher.requested == [MANIFEST_PATH]


def test_schema_error_is_rejected() -> None:
    payload = _load("stats-weekly-2026-W51.json")
    del payload["emergency"]
    source, _fetcher = _source(
        {WEEKLY_PATH: payload},
        {"stats/weekly/2026-W51": _entry(payload, WEEKLY_PATH)},
    )

    result = source.fetch_weekly("2026-W51")

    assert not result.integrity_ok
    assert result.error is not None and result.error.startswith("schema:")


def test_missing_stats_entry_and_bad_manifest_are_reported() -> None:
    source, _fetcher = _source({}, {})
    missing = source.fetch_weekly("2026-W51")
    assert missing.error == "missing_in_manifest"

    docs = {
        MANIFEST_PATH: {
            "schema_version": "1.0",
            "data_contract": {"major": 2, "minor": 0},
            "generated_at": "2026-12-22T15:00:00+02:00",
            "datasets": {},
        }
    }
    bad = StatsSource(DictFetcher(docs)).fetch_weekly("2026-W51")
    assert bad.error is not None and bad.error.startswith("manifest:")
