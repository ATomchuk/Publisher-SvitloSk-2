"""Run report construction (TZ section 9.1); output validated by schema."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from publisher.errors import SchemaInvalid
from publisher.source import SourceSnapshot
from publisher.timectx import iso
from publisher.validation import SchemaValidator

REPORT_SCHEMA = "RUN_REPORT_v1.schema.json"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def empty_counters() -> dict[str, int]:
    """Zero action counters for one output (TZ section 9.1)."""
    return {"created": 0, "edited": 0, "deleted": 0, "skipped": 0}


def build_report(
    *,
    run_id: str,
    started_at: datetime,
    finished_at: datetime,
    mode: str,
    result: str,
    snapshot: SourceSnapshot,
    profile_error: str | None,
    config: dict[str, Any],
    validator: SchemaValidator | None = None,
    outputs: dict[str, Any] | None = None,
    frozen_materials: list[str] | None = None,
    unknown_outcomes: list[str] | None = None,
    data_quality: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and schema-validate the run report document (no secrets inside)."""
    datasets: dict[str, Any] = {}
    for key, item in snapshot.datasets.items():
        entry: dict[str, Any] = {"status": item.status}
        if item.sha256 and _SHA256_RE.match(item.sha256):
            entry["sha256"] = item.sha256
        if key.startswith("gpv/") and item.payload is not None:
            notice = item.payload.get("unparsed_notice")
            entry["unparsed_notice"] = notice if isinstance(notice, str) else None
        entry["error"] = item.error
        datasets[key] = entry
    if profile_error is not None:
        datasets["profile"] = {"status": "unavailable", "error": profile_error}
    report: dict[str, Any] = {
        "run_id": run_id,
        "started_at": iso(started_at),
        "finished_at": iso(finished_at),
        "duration_ms": max(0, int((finished_at - started_at).total_seconds() * 1000)),
        "mode": mode,
        "result": result,
        "datasets": datasets,
        "outputs": outputs
        or {
            "telegram": empty_counters(),
            "facebook": empty_counters(),
            "feed": empty_counters(),
        },
        "frozen_materials": list(frozen_materials or []),
        "unknown_outcomes": list(unknown_outcomes or []),
        "unknown_datasets": list(snapshot.unknown_datasets),
        "config": config,
    }
    if data_quality:
        report["data_quality"] = data_quality
    errors = (validator or SchemaValidator()).validate_own(REPORT_SCHEMA, report)
    if errors:
        raise SchemaInvalid(f"run report schema: {errors[0]}")
    return report
