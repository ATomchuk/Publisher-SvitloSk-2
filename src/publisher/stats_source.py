"""Stats-source verification for statistical digests (plan stage 2.1).

The daily source (:mod:`publisher.source`) intentionally stays limited to the
six daily datasets.  This module reads completed ``stats/weekly`` and
``stats/monthly`` periods from the parser manifest and verifies the contract
before the digest quality gate sees them:

* the manifest entry exists and points to the canonical showcase/archive path;
* the payload passes the vendored parser schema;
* the payload period equals the requested period;
* payload and manifest statuses agree;
* the canonical JSON SHA-256 equals the manifest checksum.

Archives (``stats/<kind>/<period>``) are the primary source because they are
the archived snapshots of a completed period.  The showcase
(``stats/<kind>``) is used only when the archive entry is absent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from publisher.canonical import sha256_of_dataset
from publisher.errors import SchemaInvalid, SourceUnavailable
from publisher.source import (
    MANIFEST_PATH,
    Fetcher,
    Manifest,
    ManifestEntry,
    normalize_status,
    parse_manifest,
)
from publisher.validation import SchemaValidator

StatsKind = Literal["weekly", "monthly"]
StatsOrigin = Literal["archive", "showcase"]

STATS_SCHEMAS: dict[StatsKind, str] = {
    "weekly": "stats-weekly.schema.json",
    "monthly": "stats-monthly.schema.json",
}
STATS_PERIOD_FIELDS: dict[StatsKind, str] = {
    "weekly": "iso_week",
    "monthly": "month",
}


@dataclass
class StatsDatasetResult:
    """Outcome of fetching and verifying one weekly/monthly stats period."""

    kind: StatsKind
    period: str
    manifest_key: str | None = None
    path: str | None = None
    origin: StatsOrigin | None = None
    payload: dict[str, Any] | None = None
    sha256: str | None = None
    manifest_status: str | None = None
    error: str | None = None

    @property
    def integrity_ok(self) -> bool:
        """True when path, schema, period, status and SHA checks all passed."""
        return self.error is None and self.payload is not None


def _archive_key(kind: StatsKind, period: str) -> str:
    return f"stats/{kind}/{period}"


def _showcase_key(kind: StatsKind) -> str:
    return f"stats/{kind}"


def _archive_path(kind: StatsKind, period: str) -> str:
    return f"data/archive/stats/{kind}/{period}.json"


def _showcase_path(kind: StatsKind) -> str:
    return f"data/stats/{kind}.json"


class StatsSource:
    """Loads and verifies stats articles without touching the daily source."""

    def __init__(
        self,
        fetcher: Fetcher,
        validator: SchemaValidator | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._validator = validator or SchemaValidator()

    def load_manifest(self) -> Manifest:
        """Fetch, schema-validate and parse the parser manifest."""
        raw = self._fetcher.fetch_json(MANIFEST_PATH)
        return parse_manifest(raw, self._validator)

    def fetch(self, kind: StatsKind, period: str) -> StatsDatasetResult:
        """Fetch the archive (preferred) or showcase for ``kind`` and ``period``.

        Integrity failures are returned in ``error`` and never trigger a silent
        fallback to the other manifest entry.
        """
        try:
            manifest = self.load_manifest()
        except (SourceUnavailable, SchemaInvalid) as exc:
            return StatsDatasetResult(kind=kind, period=period, error=f"manifest: {exc}")

        candidates: tuple[tuple[StatsOrigin, str, str], ...] = (
            ("archive", _archive_key(kind, period), _archive_path(kind, period)),
            ("showcase", _showcase_key(kind), _showcase_path(kind)),
        )
        for origin, key, expected_path in candidates:
            entry = manifest.entries.get(key)
            if entry is not None:
                return self._verify(kind, period, key, expected_path, origin, entry)
        return StatsDatasetResult(kind=kind, period=period, error="missing_in_manifest")

    def fetch_weekly(self, period: str) -> StatsDatasetResult:
        """Fetch and verify one ISO week (``YYYY-WNN``)."""
        return self.fetch("weekly", period)

    def fetch_monthly(self, period: str) -> StatsDatasetResult:
        """Fetch and verify one calendar month (``YYYY-MM``)."""
        return self.fetch("monthly", period)

    def _verify(
        self,
        kind: StatsKind,
        period: str,
        key: str,
        expected_path: str,
        origin: StatsOrigin,
        entry: ManifestEntry,
    ) -> StatsDatasetResult:
        result = StatsDatasetResult(
            kind=kind,
            period=period,
            manifest_key=key,
            path=entry.path,
            origin=origin,
            manifest_status=entry.status,
        )
        if entry.path != expected_path:
            result.error = f"path_mismatch: {entry.path} != {expected_path}"
            return result
        try:
            payload = self._fetcher.fetch_json(entry.path)
        except SourceUnavailable as exc:
            result.error = f"fetch: {exc}"
            return result
        if not isinstance(payload, dict):
            result.error = "payload_not_object"
            return result
        result.payload = payload
        schema_errors = self._validator.validate_parser(STATS_SCHEMAS[kind], payload)
        if schema_errors:
            result.error = f"schema: {schema_errors[0]}"
            return result
        period_field = STATS_PERIOD_FIELDS[kind]
        if payload.get(period_field) != period:
            result.error = (
                f"period_mismatch: payload.{period_field}={payload.get(period_field)!r} "
                f"!= {period!r}"
            )
            return result
        raw_status = str(payload.get("status", ""))
        if normalize_status(raw_status) != normalize_status(entry.status):
            result.error = f"status_mismatch: payload={raw_status} manifest={entry.status}"
            return result
        computed = sha256_of_dataset(payload)
        result.sha256 = computed
        if computed != entry.sha256:
            result.error = "sha_mismatch"
            return result
        return result
