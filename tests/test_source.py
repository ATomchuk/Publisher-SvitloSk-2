"""Source verification tests on packaged fixtures (TZ sections 2.5-2.7).

Traceability: INV-SRC-001, INV-SRC-002, INV-SRC-003, REQ-SRC-002, REQ-SRC-003, REQ-SRC-004,
REQ-SRC-005, REQ-SRC-006, REQ-SRC-008
"""

import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest
import requests

from publisher.canonical import sha256_of_dataset
from publisher.errors import SchemaInvalid, SourceUnavailable
from publisher.model import parse_address_slice, parse_gpv_slice, parse_profile
from publisher.runner import run_core
from publisher.source import (
    DEFAULT_FETCH_BUDGET_SECONDS,
    RAW_FETCH_BACKOFF_SECONDS,
    RAW_FETCH_RETRIES,
    USED_KEYS,
    DataContract,
    FetchBudget,
    FixtureFetcher,
    RawFetcher,
    SourceClient,
)
from publisher.timectx import KYIV, RunContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CTX = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))


def _client(root: Path) -> SourceClient:
    fetcher = FixtureFetcher(root)
    return SourceClient(fetcher, fetcher)


def _copy_fixtures(tmp_path: Path) -> Path:
    copied = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, copied)
    return copied


def _rewrite_manifest(root: Path, mutate: object) -> None:
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutate(manifest)  # type: ignore[operator]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def test_collect_fixture_snapshot() -> None:
    snapshot = _client(FIXTURES).collect(CTX)
    assert sorted(snapshot.datasets) == sorted(USED_KEYS)
    today = snapshot.datasets["emergency/today"]
    assert today.integrity_ok and today.usable and today.status == "ok"
    assert today.sha256
    gpv_tomorrow = snapshot.datasets["gpv/tomorrow"]
    assert gpv_tomorrow.integrity_ok and not gpv_tomorrow.usable
    assert gpv_tomorrow.status == "waiting" and gpv_tomorrow.error is None
    assert snapshot.profile is not None and snapshot.profile_error is None
    assert "planned/upcoming" in snapshot.unknown_datasets
    assert "stats/daily" in snapshot.unknown_datasets


def test_bad_sha_is_integrity_error(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    _rewrite_manifest(root, lambda m: m["datasets"]["emergency/today"].update(sha256="0" * 64))
    snapshot = _client(root).collect(CTX)
    broken = snapshot.datasets["emergency/today"]
    assert broken.error == "sha_mismatch" and not broken.usable


def test_missing_manifest_entry_is_error(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    _rewrite_manifest(root, lambda m: m["datasets"].pop("gpv/tomorrow"))
    snapshot = _client(root).collect(CTX)
    assert snapshot.datasets["gpv/tomorrow"].error == "missing_in_manifest"


def test_empty_ok_usable_but_waiting_not(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    for synthetic, _expected in (
        ("synthetic-address-empty-ok.json", True),
        ("synthetic-address-waiting.json", False),
    ):
        payload = json.loads((root / synthetic).read_text(encoding="utf-8"))
        (root / "planned-today.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        digest = sha256_of_dataset(payload)

        def mutate(
            manifest: dict, digest: str = digest, status: str = str(payload["status"])
        ) -> None:
            manifest["datasets"]["planned/today"]["sha256"] = digest
            manifest["datasets"]["planned/today"]["status"] = status

        _rewrite_manifest(root, mutate)
        result = _client(root).collect(CTX).datasets["planned/today"]
        assert result.integrity_ok
        assert result.usable is _expected


def test_canceled_slice_with_active_event_is_an_error(tmp_path: Path) -> None:
    """TZ 2.6: an active event inside a canceled slice forbids publication."""
    root = _copy_fixtures(tmp_path)
    payload = json.loads(
        (root / "synthetic-address-canceled-with-active.json").read_text(encoding="utf-8")
    )
    (root / "planned-today.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    digest = sha256_of_dataset(payload)

    def mutate(manifest: dict) -> None:
        manifest["datasets"]["planned/today"]["sha256"] = digest
        manifest["datasets"]["planned/today"]["status"] = str(payload["status"])

    _rewrite_manifest(root, mutate)
    result = _client(root).collect(CTX).datasets["planned/today"]
    assert result.error == "canceled_with_active"
    assert result.integrity_ok is False
    assert result.usable is False


def test_date_mismatch_is_error(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    payload = json.loads((root / "planned-today.json").read_text(encoding="utf-8"))
    payload["date"] = "2026-12-12"
    (root / "planned-today.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    def mutate(manifest: dict) -> None:
        manifest["datasets"]["planned/today"]["sha256"] = sha256_of_dataset(payload)

    _rewrite_manifest(root, mutate)
    result = _client(root).collect(CTX).datasets["planned/today"]
    assert result.error and result.error.startswith("date_mismatch")
    assert result.usable is False


def test_dataset_slice_mismatch_is_error(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    payload = json.loads((root / "planned-today.json").read_text(encoding="utf-8"))
    payload["slice"] = "tomorrow"
    (root / "planned-today.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    def mutate(manifest: dict) -> None:
        manifest["datasets"]["planned/today"]["sha256"] = sha256_of_dataset(payload)

    _rewrite_manifest(root, mutate)
    result = _client(root).collect(CTX).datasets["planned/today"]
    assert result.error == "dataset_slice_mismatch"
    assert result.usable is False


def test_status_mismatch_is_error(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    payload = json.loads((root / "planned-today.json").read_text(encoding="utf-8"))
    payload["status"] = "stale"
    (root / "planned-today.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    def mutate(manifest: dict) -> None:
        manifest["datasets"]["planned/today"]["sha256"] = sha256_of_dataset(payload)

    _rewrite_manifest(root, mutate)
    result = _client(root).collect(CTX).datasets["planned/today"]
    assert result.error and result.error.startswith("status_mismatch")
    assert result.usable is False


def test_models_parse_fixture_payloads() -> None:
    snapshot = _client(FIXTURES).collect(CTX)
    emergency = snapshot.datasets["emergency/today"]
    assert emergency.payload is not None
    slice_model = parse_address_slice("emergency/today", emergency.payload)
    assert slice_model.date == "2026-12-11"
    for event in slice_model.events:
        assert event.event_uid.startswith(("em-", "pl-"))
        assert event.starts_at is not None and event.starts_at.tzinfo is not None

    gpv = snapshot.datasets["gpv/today"]
    assert gpv.payload is not None
    gpv_model = parse_gpv_slice("gpv/today", gpv.payload)
    assert len(gpv_model.subqueues) == 12
    for subqueue in gpv_model.subqueues.values():
        assert len(subqueue.grid_48) == 48

    assert snapshot.profile is not None
    profile = parse_profile(snapshot.profile)
    assert profile.community_id == "UA68040390000011141"
    assert "UA68040390010084208" in profile.settlements


def test_fixture_fetcher_missing_file(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(tmp_path)
    with pytest.raises(Exception, match="unreadable"):
        fetcher.fetch_json("data/manifest.json")


def test_manifest_without_data_contract_is_accepted(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    _rewrite_manifest(root, lambda m: m.pop("data_contract", None))
    client = _client(root)
    assert client.load_manifest().data_contract is None
    snapshot = client.collect(CTX)
    assert snapshot.data_contract is None
    assert snapshot.datasets["emergency/today"].usable is True


@pytest.mark.parametrize("minor", [0, 3])
def test_manifest_data_contract_major_1_is_accepted(tmp_path: Path, minor: int) -> None:
    root = _copy_fixtures(tmp_path)
    _rewrite_manifest(
        root,
        lambda m: m.update(data_contract={"major": 1, "minor": minor}),
    )
    client = _client(root)
    expected = DataContract(major=1, minor=minor)
    assert client.load_manifest().data_contract == expected
    snapshot = client.collect(CTX)
    assert snapshot.data_contract == expected
    assert snapshot.datasets["emergency/today"].usable is True


def test_manifest_data_contract_unsupported_major_fails_closed(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    _rewrite_manifest(
        root,
        lambda m: m.update(data_contract={"major": 2, "minor": 0}),
    )
    client = _client(root)
    with pytest.raises(SchemaInvalid, match=r"data_contract.*major=2"):
        client.load_manifest()
    run = run_core(source=client, ctx=CTX, mode="dry-run")
    assert run.result == "failed"
    assert run.fatal_error is not None
    assert "data_contract" in run.fatal_error
    assert "major=2" in run.fatal_error
    assert run.snapshot.datasets == {}


def test_schema_invalid_manifest_fails_closed(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    _rewrite_manifest(root, lambda m: m.pop("datasets", None))
    client = _client(root)
    with pytest.raises(SchemaInvalid):
        client.load_manifest()
    run = run_core(source=client, ctx=CTX, mode="dry-run")
    assert run.result == "failed"
    assert run.fatal_error is not None
    assert run.snapshot.datasets == {}


def test_schema_invalid_address_slice_rejected(tmp_path: Path) -> None:
    root = _copy_fixtures(tmp_path)
    payload = json.loads((root / "planned-today.json").read_text(encoding="utf-8"))
    payload.pop("events", None)
    (root / "planned-today.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    def mutate(manifest: dict) -> None:
        manifest["datasets"]["planned/today"]["sha256"] = sha256_of_dataset(payload)

    _rewrite_manifest(root, mutate)
    result = _client(root).collect(CTX).datasets["planned/today"]
    assert result.error is not None and "schema" in result.error
    assert result.integrity_ok is False
    assert result.usable is False


class _FakeSession:
    def __init__(self, responses: list[requests.Response]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def get(self, url: str, timeout: tuple[int, int], headers: dict[str, str]) -> requests.Response:
        response = self._responses[min(self.calls, len(self._responses) - 1)]
        self.calls += 1
        return response


def _make_response(status_code: int, payload: object = None) -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response.url = "https://example.invalid/data/gpv/today.json"
    if payload is not None:
        response._content = json.dumps(payload).encode("utf-8")
    return response


def test_raw_fetcher_retries_on_503_then_succeeds() -> None:
    session = _FakeSession(
        [
            _make_response(503),
            _make_response(503),
            _make_response(503),
            _make_response(200, {"ok": True}),
        ]
    )
    delays: list[float] = []
    fetcher = RawFetcher("https://example.invalid", session=session, sleep=delays.append)  # type: ignore[arg-type]

    result = fetcher.fetch_json("data/gpv/today.json")

    assert result == {"ok": True}
    assert session.calls == 4
    assert len(delays) == 3
    for delay, base in zip(delays, RAW_FETCH_BACKOFF_SECONDS, strict=False):
        assert base * 0.8 <= delay <= base * 1.2


def test_raw_fetcher_exhausts_retries_on_persistent_503() -> None:
    session = _FakeSession([_make_response(503)])
    delays: list[float] = []
    fetcher = RawFetcher("https://example.invalid", session=session, sleep=delays.append)  # type: ignore[arg-type]

    with pytest.raises(SourceUnavailable, match="503"):
        fetcher.fetch_json("data/gpv/today.json")

    assert session.calls == RAW_FETCH_RETRIES + 1
    assert len(delays) == RAW_FETCH_RETRIES
    for delay, base in zip(delays, RAW_FETCH_BACKOFF_SECONDS, strict=True):
        assert base * 0.8 <= delay <= base * 1.2


def test_raw_fetcher_skips_retry_on_404_and_retries_on_429() -> None:
    session_404 = _FakeSession([_make_response(404)])
    delays_404: list[float] = []
    fetcher_404 = RawFetcher(
        "https://example.invalid", session=session_404, sleep=delays_404.append
    )  # type: ignore[arg-type]

    with pytest.raises(SourceUnavailable, match="404"):
        fetcher_404.fetch_json("data/gpv/today.json")

    assert session_404.calls == 1
    assert delays_404 == []

    session_429 = _FakeSession([_make_response(429), _make_response(200, {"ok": True})])
    delays_429: list[float] = []
    fetcher_429 = RawFetcher(
        "https://example.invalid", session=session_429, sleep=delays_429.append
    )  # type: ignore[arg-type]

    assert fetcher_429.fetch_json("data/gpv/today.json") == {"ok": True}
    assert session_429.calls == 2
    assert len(delays_429) == 1
    assert RAW_FETCH_BACKOFF_SECONDS[0] * 0.8 <= delays_429[0] <= RAW_FETCH_BACKOFF_SECONDS[0] * 1.2


def test_fetch_budget_expired_before_request_makes_no_http_call() -> None:
    now = [0.0]
    budget = FetchBudget(timeout_seconds=5.0, clock=lambda: now[0])
    now[0] = 6.0
    session = _FakeSession([_make_response(200, {"ok": True})])
    fetcher = RawFetcher(
        "https://example.invalid",
        session=session,  # type: ignore[arg-type]
        budget=budget,
    )

    with pytest.raises(SourceUnavailable, match="budget"):
        fetcher.fetch_json("data/gpv/today.json")

    assert session.calls == 0
    assert budget.tripped
    assert budget.tripped_reason == "time budget exhausted"


def test_fetch_budget_stops_before_a_sleep_longer_than_remaining_time() -> None:
    now = [0.0]
    budget = FetchBudget(timeout_seconds=1.0, clock=lambda: now[0])
    delays: list[float] = []
    session = _FakeSession([_make_response(503), _make_response(200, {"ok": True})])
    fetcher = RawFetcher(
        "https://example.invalid",
        session=session,  # type: ignore[arg-type]
        sleep=delays.append,
        budget=budget,
    )

    with pytest.raises(SourceUnavailable, match="budget"):
        fetcher.fetch_json("data/gpv/today.json")

    assert session.calls == 1
    assert delays == []
    assert budget.tripped_reason == "time budget exhausted before next retry"


def test_fetch_budget_is_not_tripped_by_definitive_404() -> None:
    budget = FetchBudget(timeout_seconds=120.0)
    session = _FakeSession([_make_response(404)])
    fetcher = RawFetcher(
        "https://example.invalid",
        session=session,  # type: ignore[arg-type]
        budget=budget,
    )

    with pytest.raises(SourceUnavailable, match="404"):
        fetcher.fetch_json("data/gpv/today.json")

    assert session.calls == 1
    assert not budget.tripped


class _ManifestThenFailureSession:
    """Returns the fixture manifest, then 503 for every dataset request."""

    def __init__(self, manifest: dict[str, object]) -> None:
        self._manifest = manifest
        self.calls: list[str] = []

    def get(self, url: str, timeout: tuple[int, int], headers: dict[str, str]) -> requests.Response:
        del timeout, headers
        self.calls.append(url)
        if url.endswith("data/manifest.json"):
            return _make_response(200, self._manifest)
        return _make_response(503)


def test_source_client_shared_budget_trips_after_first_exhausted_fetch() -> None:
    """A persistent 503 on the first dataset must not replay backoff for every key."""
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    session = _ManifestThenFailureSession(manifest)
    delays: list[float] = []
    data_fetcher = RawFetcher(
        "https://example.invalid/data",
        session=session,  # type: ignore[arg-type]
        sleep=delays.append,
    )
    profile_fetcher = RawFetcher(
        "https://example.invalid/main",
        session=session,  # type: ignore[arg-type]
        sleep=delays.append,
    )
    client = SourceClient(data_fetcher, profile_fetcher, fetch_budget_seconds=120.0)

    snapshot = client.collect(CTX)

    # manifest + all attempts for the first dataset only
    assert len(session.calls) == 1 + RAW_FETCH_RETRIES + 1
    assert (
        sum(url.endswith("data/emergency/today.json") for url in session.calls)
        == RAW_FETCH_RETRIES + 1
    )
    assert len(delays) == RAW_FETCH_RETRIES
    assert snapshot.datasets[USED_KEYS[0]].error is not None
    assert snapshot.datasets[USED_KEYS[0]].error.startswith("fetch: fetch failed")
    for key in USED_KEYS[1:]:
        error = snapshot.datasets[key].error
        assert error is not None and error.startswith("fetch: fetch budget exhausted")
    assert snapshot.profile is None
    assert snapshot.profile_error is not None
    assert snapshot.profile_error.startswith("fetch: fetch budget exhausted")
    # Budget is scoped to collect(); explicit RawFetcher budgets are restored.
    assert data_fetcher.budget is None
    assert profile_fetcher.budget is None


def test_source_client_default_fetch_budget_is_documented_constant() -> None:
    assert DEFAULT_FETCH_BUDGET_SECONDS == 120.0
    assert FetchBudget().timeout_seconds == DEFAULT_FETCH_BUDGET_SECONDS
    with pytest.raises(ValueError):
        FetchBudget(timeout_seconds=-1)
