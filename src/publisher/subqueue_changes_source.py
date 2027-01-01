"""Source verification for parser ``subqueues/changes`` dataset (ADR-0008).

Traceability: REQ-SRC-009.

Reads ``data/subqueues/changes.json`` via the parser manifest and verifies the
contract before mass-change announcement logic sees it:

* manifest passes schema and ``data_contract.major`` check (via ``parse_manifest``);
* the ``subqueues/changes`` manifest entry exists and points to the canonical path;
* the payload passes the vendored ``subqueue-changes.schema.json``;
* payload and manifest statuses agree after normalization;
* canonical JSON SHA-256 equals the manifest checksum.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from publisher.canonical import sha256_of_dataset
from publisher.errors import SchemaInvalid, SourceUnavailable
from publisher.source import (
    MANIFEST_PATH,
    DataContract,
    Fetcher,
    Manifest,
    ManifestEntry,
    normalize_status,
    parse_manifest,
)
from publisher.validation import SchemaValidator

SUBQUEUE_CHANGES_KEY = "subqueues/changes"
SUBQUEUE_CHANGES_PATH = "data/subqueues/changes.json"
SUBQUEUE_CHANGES_SCHEMA = "subqueue-changes.schema.json"


@dataclass
class SubqueueChangesResult:
    """Outcome of fetching and verifying ``subqueues/changes``."""

    path: str | None = None
    status: str = "unavailable"
    manifest_status: str | None = None
    payload: dict[str, Any] | None = None
    sha256: str | None = None
    error: str | None = None
    manifest_generated_at: str | None = None
    data_contract: DataContract | None = None

    @property
    def integrity_ok(self) -> bool:
        """True when path, schema, status and SHA checks all passed."""
        return self.error is None and self.payload is not None


class SubqueueChangesSource:
    """Loads and verifies ``subqueues/changes`` without touching daily datasets."""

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

    def fetch(self) -> SubqueueChangesResult:
        """Fetch and verify ``data/subqueues/changes.json`` via the manifest."""
        try:
            manifest = self.load_manifest()
        except (SourceUnavailable, SchemaInvalid) as exc:
            return SubqueueChangesResult(error=f"manifest: {exc}")

        entry = manifest.entries.get(SUBQUEUE_CHANGES_KEY)
        if entry is None:
            return SubqueueChangesResult(
                error="missing_in_manifest",
                manifest_generated_at=manifest.generated_at,
                data_contract=manifest.data_contract,
            )
        return self._verify(manifest, entry)

    def _verify(self, manifest: Manifest, entry: ManifestEntry) -> SubqueueChangesResult:
        result = SubqueueChangesResult(
            path=entry.path,
            manifest_status=entry.status,
            manifest_generated_at=manifest.generated_at,
            data_contract=manifest.data_contract,
        )
        if entry.path != SUBQUEUE_CHANGES_PATH:
            result.error = f"path_mismatch: {entry.path} != {SUBQUEUE_CHANGES_PATH}"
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
        raw_status = str(payload.get("status", ""))
        result.status = raw_status or "unavailable"
        schema_errors = self._validator.validate_parser(SUBQUEUE_CHANGES_SCHEMA, payload)
        if schema_errors:
            result.error = f"schema: {schema_errors[0]}"
            return result
        if normalize_status(raw_status) != normalize_status(entry.status):
            result.error = f"status_mismatch: payload={raw_status} manifest={entry.status}"
            return result
        computed = sha256_of_dataset(payload)
        result.sha256 = computed
        if computed != entry.sha256:
            result.error = "sha_mismatch"
            return result
        return result
