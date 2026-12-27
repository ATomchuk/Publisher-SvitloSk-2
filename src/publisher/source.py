"""Parser source reading and the six-step manifest verification (TZ sections 2.1-2.7)."""

from __future__ import annotations

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import requests

from publisher.canonical import sha256_of_dataset
from publisher.errors import SchemaInvalid, SourceUnavailable
from publisher.timectx import RunContext
from publisher.validation import SchemaValidator

MANIFEST_PATH = "data/manifest.json"
PROFILE_PATH = "data/reference/community-profile.json"
RAW_FETCH_RETRIES = 4
RAW_FETCH_BACKOFF_SECONDS: tuple[float, ...] = (2.0, 4.0, 8.0, 16.0)
DEFAULT_FETCH_BUDGET_SECONDS = 120.0
SUPPORTED_DATA_CONTRACT_MAJOR = 1
USED_KEYS: tuple[str, ...] = (
    "emergency/today",
    "emergency/tomorrow",
    "planned/today",
    "planned/tomorrow",
    "gpv/today",
    "gpv/tomorrow",
)
EXPECTED_PATHS: dict[str, str] = {key: f"data/{key}.json" for key in USED_KEYS}
STATUS_NORMALIZE: dict[str, str] = {"initial": "ok", "updated": "ok", "expired": "stale"}
ADDRESS_SCHEMA = "address-slice.schema.json"
GPV_SCHEMA = "gpv-slice.schema.json"
GPV_RENDERABLE_STATUSES = frozenset({"initial", "updated", "canceled"})


def normalize_status(status: str) -> str:
    """Map slice statuses to manifest statuses (TZ section 2.5 step 5)."""
    return STATUS_NORMALIZE.get(status, status)


def _is_gpv(key: str) -> bool:
    return key.startswith("gpv/")


def _slice_name(key: str) -> str:
    return key.split("/", 1)[1]


def _dataset_name(key: str) -> str:
    return key.split("/", 1)[0]


class Fetcher(Protocol):
    """Fetches one JSON document by repository-relative path."""

    def fetch_json(self, path: str) -> Any:  # noqa: ANN401 - decoded JSON value
        """Return the parsed JSON document at ``path``."""
        ...


@dataclass
class FetchBudget:
    """Shared time budget and circuit breaker for all source fetches in one run.

    ``RawFetcher`` checks the budget before every attempt and before sleeping.
    When retries of a transient error are exhausted (or the deadline is reached)
    the budget is tripped, so ``SourceClient.collect()`` does not repeat the
    same backoff for every remaining dataset. A definitive 4xx response does
    not trip the shared budget: only that dataset fails.
    """

    timeout_seconds: float = DEFAULT_FETCH_BUDGET_SECONDS
    clock: Callable[[], float] = time.monotonic
    _deadline: float = field(init=False, repr=False)
    _tripped_reason: str | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.timeout_seconds < 0:
            raise ValueError("fetch budget timeout must be non-negative")
        self._deadline = self.clock() + self.timeout_seconds

    @property
    def tripped(self) -> bool:
        return self._tripped_reason is not None

    @property
    def tripped_reason(self) -> str | None:
        return self._tripped_reason

    def remaining(self) -> float:
        return max(0.0, self._deadline - self.clock())

    def expired(self) -> bool:
        return self.remaining() <= 0

    def trip(self, reason: str) -> None:
        if self._tripped_reason is None:
            self._tripped_reason = reason


class RawFetcher:
    """Fetches JSON over HTTPS with idempotent retries (TZ section 6.5)."""

    def __init__(
        self,
        base_url: str,
        session: requests.Session | None = None,
        retries: int = RAW_FETCH_RETRIES,
        *,
        backoff_seconds: tuple[float, ...] = RAW_FETCH_BACKOFF_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        budget: FetchBudget | None = None,
    ) -> None:
        self._base = base_url.rstrip("/") + "/"
        self._session = session or requests.Session()
        self._retries = retries
        self._backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._budget = budget

    @property
    def budget(self) -> FetchBudget | None:
        return self._budget

    def set_budget(self, budget: FetchBudget | None) -> None:
        """Attach or clear a shared run budget (used by ``SourceClient``)."""
        self._budget = budget

    def fetch_json(self, path: str) -> Any:  # noqa: ANN401 - decoded JSON value
        """GET ``base_url + path``; retry transient errors, then raise."""
        last_error: Exception | None = None
        definitive = False
        for attempt in range(self._retries + 1):
            if self._budget is not None:
                if self._budget.tripped:
                    raise SourceUnavailable(
                        f"fetch budget exhausted for {path}: {self._budget.tripped_reason}"
                    )
                if self._budget.expired():
                    self._budget.trip("time budget exhausted")
                    raise SourceUnavailable(
                        f"fetch budget exhausted for {path}: {self._budget.tripped_reason}"
                    )
            try:
                response = self._session.get(
                    self._base + path,
                    timeout=(10, 30),
                    headers={"User-Agent": "publisher-svitlosk2"},
                )
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if (
                    isinstance(exc, requests.HTTPError)
                    and exc.response is not None
                    and 400 <= exc.response.status_code < 500
                    and exc.response.status_code != 429
                ):
                    definitive = True
                    break
                if self._budget is not None and self._budget.expired():
                    self._budget.trip("time budget exhausted")
                    break
                if attempt < self._retries and self._backoff_seconds:
                    delay = self._backoff_seconds[
                        min(attempt, len(self._backoff_seconds) - 1)
                    ] * random.uniform(0.8, 1.2)
                    if self._budget is not None and delay > self._budget.remaining():
                        self._budget.trip("time budget exhausted before next retry")
                        break
                    self._sleep(delay)
        if self._budget is not None and not definitive and last_error is not None:
            self._budget.trip(f"retries exhausted for {path}: {last_error}")
        suffix = (
            f" ({self._budget.tripped_reason})"
            if self._budget is not None and self._budget.tripped
            else ""
        )
        raise SourceUnavailable(f"fetch failed for {path}: {last_error}{suffix}") from last_error


class FixtureFetcher:
    """Reads the packaged ``fixtures/`` snapshot by manifest path (offline tests)."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def fetch_json(self, path: str) -> Any:  # noqa: ANN401 - decoded JSON value
        """Map a repository path to its flattened fixture file."""
        if path == MANIFEST_PATH:
            name = "manifest.json"
        elif path == PROFILE_PATH:
            name = "community-profile.json"
        else:
            name = path.removeprefix("data/").replace("/", "-")
        file_path = self._root / name
        try:
            return json.loads(file_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SourceUnavailable(f"fixture {name} unreadable: {exc}") from exc


@dataclass(frozen=True)
class ManifestEntry:
    """One dataset record from the parser manifest."""

    path: str
    sha256: str
    date: str | None
    status: str
    schema_version: str | None


@dataclass(frozen=True)
class DataContract:
    """Optional parser data_contract version declared in manifest.json."""

    major: int
    minor: int


@dataclass(frozen=True)
class Manifest:
    """Parsed parser manifest."""

    entries: dict[str, ManifestEntry]
    generated_at: str | None = None
    data_contract: DataContract | None = None


@dataclass
class DatasetResult:
    """Outcome of the six-step verification for one dataset (TZ section 2.5)."""

    key: str
    status: str = "unavailable"
    manifest_status: str | None = None
    payload: dict[str, Any] | None = None
    sha256: str | None = None
    error: str | None = None
    usable: bool = False

    @property
    def integrity_ok(self) -> bool:
        """True when schema/date/status/SHA all passed (regardless of status)."""
        return self.error is None and self.payload is not None


@dataclass
class SourceSnapshot:
    """All verified datasets plus the community profile of one run."""

    datasets: dict[str, DatasetResult] = field(default_factory=dict)
    profile: dict[str, Any] | None = None
    profile_error: str | None = None
    unknown_datasets: list[str] = field(default_factory=list)
    #: ``generated_at`` of the parser manifest; the age of the source data.
    manifest_generated_at: str | None = None
    data_contract: DataContract | None = None


def parse_manifest(raw: Any, validator: SchemaValidator) -> Manifest:
    """Validate a raw parser manifest and convert it to :class:`Manifest`."""
    if not isinstance(raw, dict):
        raise SourceUnavailable("manifest is not a JSON object")
    errors = validator.validate_parser("manifest.schema.json", raw)
    if errors:
        raise SchemaInvalid(f"manifest schema: {errors[0]}")
    data_contract: DataContract | None = None
    raw_contract = raw.get("data_contract")
    if raw_contract is not None:
        if not isinstance(raw_contract, dict):
            raise SchemaInvalid("manifest data_contract: expected object")
        major = raw_contract.get("major")
        minor = raw_contract.get("minor")
        if (
            not isinstance(major, int)
            or isinstance(major, bool)
            or not isinstance(minor, int)
            or isinstance(minor, bool)
            or minor < 0
        ):
            raise SchemaInvalid("manifest data_contract: invalid major/minor version")
        if major != SUPPORTED_DATA_CONTRACT_MAJOR:
            raise SchemaInvalid(
                f"manifest data_contract: unsupported major={major} "
                f"(supported major={SUPPORTED_DATA_CONTRACT_MAJOR})"
            )
        data_contract = DataContract(major=major, minor=minor)
    entries: dict[str, ManifestEntry] = {}
    raw_datasets = raw.get("datasets")
    if not isinstance(raw_datasets, dict):
        raise SchemaInvalid("manifest schema: datasets is not an object")
    for key, value in raw_datasets.items():
        if not isinstance(value, dict):
            continue
        entries[str(key)] = ManifestEntry(
            path=str(value.get("path", "")),
            sha256=str(value.get("sha256", "")),
            date=value.get("date") if isinstance(value.get("date"), str) else None,
            status=str(value.get("status", "")),
            schema_version=str(value.get("schema_version", "")) or None,
        )
    generated_at = raw.get("generated_at")
    return Manifest(
        entries=entries,
        generated_at=generated_at if isinstance(generated_at, str) else None,
        data_contract=data_contract,
    )


class SourceClient:
    """Reads the parser source and verifies every used dataset (fail-closed)."""

    def __init__(
        self,
        data_fetcher: Fetcher,
        profile_fetcher: Fetcher,
        validator: SchemaValidator | None = None,
        *,
        fetch_budget_seconds: float | None = DEFAULT_FETCH_BUDGET_SECONDS,
    ) -> None:
        self._data = data_fetcher
        self._profile_fetcher = profile_fetcher
        self._validator = validator or SchemaValidator()
        self._fetch_budget_seconds = fetch_budget_seconds

    def load_manifest(self) -> Manifest:
        """Fetch and schema-validate the manifest; raise on any failure."""
        raw = self._data.fetch_json(MANIFEST_PATH)
        return parse_manifest(raw, self._validator)

    def verify_dataset(self, key: str, ctx: RunContext, manifest: Manifest) -> DatasetResult:
        """Run the six verification steps for one used dataset key."""
        result = DatasetResult(key=key)
        entry = manifest.entries.get(key)
        if entry is None:
            result.error = "missing_in_manifest"
            return result
        result.manifest_status = entry.status
        if entry.path != EXPECTED_PATHS[key]:
            result.error = f"path_mismatch: {entry.path} != {EXPECTED_PATHS[key]}"
            return result
        try:
            payload = self._data.fetch_json(entry.path)
        except SourceUnavailable as exc:
            result.error = f"fetch: {exc}"
            return result
        if not isinstance(payload, dict):
            result.error = "payload_not_object"
            return result
        result.payload = payload
        raw_status = str(payload.get("status", ""))
        result.status = raw_status or "unavailable"
        schema_name = GPV_SCHEMA if _is_gpv(key) else ADDRESS_SCHEMA
        schema_errors = self._validator.validate_parser(schema_name, payload)
        if schema_errors:
            result.error = f"schema: {schema_errors[0]}"
            return result
        if payload.get("dataset") != _dataset_name(key) or payload.get("slice") != _slice_name(key):
            result.error = "dataset_slice_mismatch"
            return result
        expected_date = ctx.today if _slice_name(key) == "today" else ctx.tomorrow
        if str(payload.get("date", "")) != expected_date.isoformat():
            result.error = f"date_mismatch: {payload.get('date')} != {expected_date.isoformat()}"
            return result
        if normalize_status(raw_status) != normalize_status(entry.status):
            result.error = f"status_mismatch: payload={raw_status} manifest={entry.status}"
            return result
        computed = sha256_of_dataset(payload)
        result.sha256 = computed
        if computed != entry.sha256:
            result.error = "sha_mismatch"
            return result
        if raw_status == "canceled":
            events = payload.get("events")
            if isinstance(events, list) and any(
                isinstance(event, dict) and event.get("state") == "active" for event in events
            ):
                # TZ 2.6: a canceled slice must not contain live events; the
                # pair is contradictory, so nothing is published from it.
                result.error = "canceled_with_active"
                return result
        if _is_gpv(key):
            result.usable = raw_status in GPV_RENDERABLE_STATUSES
        else:
            result.usable = normalize_status(raw_status) == "ok"
        return result

    def load_profile(self) -> tuple[dict[str, Any] | None, str | None]:
        """Fetch and validate the community profile from branch ``main``."""
        try:
            raw = self._profile_fetcher.fetch_json(PROFILE_PATH)
        except SourceUnavailable as exc:
            return None, f"fetch: {exc}"
        if not isinstance(raw, dict):
            return None, "profile_not_object"
        errors = self._validator.validate_parser("community-profile.schema.json", raw)
        if errors:
            return None, f"schema: {errors[0]}"
        return raw, None

    def collect(self, ctx: RunContext) -> SourceSnapshot:
        """Verify all used datasets and load the profile (manifest errors raise)."""
        raw_fetchers: list[RawFetcher] = []
        for fetcher in (self._data, self._profile_fetcher):
            if isinstance(fetcher, RawFetcher) and all(
                fetcher is not existing for existing in raw_fetchers
            ):
                raw_fetchers.append(fetcher)
        if self._fetch_budget_seconds is None or not raw_fetchers:
            return self._collect(ctx)
        budget = FetchBudget(timeout_seconds=self._fetch_budget_seconds)
        previous = [(fetcher, fetcher.budget) for fetcher in raw_fetchers]
        for fetcher in raw_fetchers:
            fetcher.set_budget(budget)
        try:
            return self._collect(ctx)
        finally:
            for fetcher, old_budget in previous:
                fetcher.set_budget(old_budget)

    def _collect(self, ctx: RunContext) -> SourceSnapshot:
        manifest = self.load_manifest()
        snapshot = SourceSnapshot(
            unknown_datasets=sorted(set(manifest.entries) - set(USED_KEYS)),
            manifest_generated_at=manifest.generated_at,
            data_contract=manifest.data_contract,
        )
        for key in USED_KEYS:
            snapshot.datasets[key] = self.verify_dataset(key, ctx, manifest)
        snapshot.profile, snapshot.profile_error = self.load_profile()
        return snapshot
