"""Contract tests for the digest-state publication journal.

Traceability: REQ-STATS-004, INV-STATS-002

Covers the ``digest-state.json`` shape (``schemas/DIGEST_STATE_v1.schema.json``),
atomic UTF-8/LF writes, fail-closed reads and the idempotency policy of
``ensure_publication``: one record per kind+period, existing records are never
silently overwritten when revision/SHA differ, and alert dedup keys are
recorded once.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from publisher.digest_state import (
    DIGEST_STATE_FILENAME,
    DIGEST_STATE_SCHEMA,
    DIGEST_STATE_SCHEMA_VERSION,
    add_alert_key,
    alert_key_sent,
    empty_digest_state,
    ensure_publication,
    find_publication,
    load_digest_state,
    write_digest_state,
)
from publisher.errors import StateCorrupt
from publisher.validation import SchemaValidator

REPO_ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-12-22T08:30:00+02:00"
PUBLISHED_AT = "2026-12-22T08:31:00+02:00"
SHA_A = "a" * 64
SHA_B = "b" * 64


@pytest.fixture
def journal_dir() -> Iterator[Path]:
    """Self-cleaning workspace scratch dir (survives restricted sandbox ACLs)."""
    base = REPO_ROOT / "tmp" / "pytest-digest-state"
    base.mkdir(parents=True, exist_ok=True)
    workdir = base / f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
    workdir.mkdir()
    try:
        yield workdir
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        (REPO_ROOT / "schemas" / DIGEST_STATE_SCHEMA).read_text(encoding="utf-8")
    )
    return loaded


def _published_state() -> dict[str, Any]:
    """One fully published weekly digest plus its last_weekly marker."""
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind="weekly",
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW,
    )
    record.update(
        status="published",
        telegram={"remote_id": "123", "published_at": PUBLISHED_AT},
        facebook={"remote_id": "456", "published_at": "2026-12-22T08:32:00+02:00"},
        first_published_at=PUBLISHED_AT,
    )
    state["last_weekly"] = "2026-W51"
    return state


def _with(func: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    state = _published_state()
    func(state)
    return state


# ---------------------------------------------------------------------------
# Empty state, missing file and schema basics
# ---------------------------------------------------------------------------


def test_empty_state_is_schema_valid_and_matches_contract() -> None:
    state = empty_digest_state()

    assert state == {
        "schema_version": 1,
        "last_weekly": None,
        "last_monthly": None,
        "publications": [],
        "alerts_sent": [],
    }
    assert state["schema_version"] == DIGEST_STATE_SCHEMA_VERSION
    assert DIGEST_STATE_FILENAME == "digest-state.json"
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, state) == []
    # A fresh object every call: callers may mutate it freely.
    state["alerts_sent"].append("x")
    assert empty_digest_state()["alerts_sent"] == []


def test_load_missing_file_returns_fresh_empty_state(journal_dir: Path) -> None:
    path = journal_dir / "nested" / DIGEST_STATE_FILENAME
    first = load_digest_state(path)
    second = load_digest_state(path)

    assert first == empty_digest_state()
    assert second == empty_digest_state()
    assert first is not second
    assert first["publications"] is not second["publications"]
    assert not path.exists()


def test_schema_is_draft_2020_12_and_strict() -> None:
    schema = _schema()

    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {
        "schema_version",
        "last_weekly",
        "last_monthly",
        "publications",
        "alerts_sent",
    }
    assert schema["properties"]["schema_version"] == {"const": 1, "type": "integer"}
    publication = schema["$defs"]["publication"]
    assert publication["additionalProperties"] is False
    assert set(publication["required"]) == {
        "kind",
        "period",
        "revision",
        "source_sha256",
        "status",
        "telegram",
        "facebook",
        "first_published_at",
    }
    assert publication["properties"]["status"]["enum"] == [
        "published",
        "partial",
        "unknown_outcome",
    ]
    channel_success = schema["$defs"]["channelSuccess"]
    assert isinstance(channel_success, dict)
    assert channel_success["additionalProperties"] is False
    # The validator must accept the draft keyword used for per-publication periods.
    assert (
        SchemaValidator().validate_own(
            DIGEST_STATE_SCHEMA,
            {
                "schema_version": 1,
                "last_weekly": None,
                "last_monthly": "2026-12",
                "publications": [
                    {
                        "kind": "monthly",
                        "period": "2026-12",
                        "revision": 3,
                        "source_sha256": SHA_B,
                        "status": "published",
                        "telegram": None,
                        "facebook": None,
                        "first_published_at": None,
                    }
                ],
                "alerts_sent": [],
            },
        )
        == []
    )


# ---------------------------------------------------------------------------
# Atomic write / load round-trip
# ---------------------------------------------------------------------------


def test_write_then_load_roundtrip_is_utf8_lf_atomic(journal_dir: Path) -> None:
    state = _published_state()
    record = find_publication(state, "weekly", "2026-W51")
    assert record is not None
    record["post_publish_changes"].append(
        {
            "revision": 2,
            "source_sha256": SHA_B,
            "observed_at": "2026-12-23T09:00:00+02:00",
            "alerted": True,
        }
    )
    record["previous_remote_ids"].append({"revision": 1, "telegram": "120", "facebook": "450"})
    add_alert_key(state, "digest:weekly:2026-W51:post-publish:r2:алерт")
    path = journal_dir / DIGEST_STATE_FILENAME

    write_digest_state(path, state)

    raw = path.read_bytes()
    assert raw.endswith(b"\n")
    assert b"\r" not in raw
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert "алерт".encode() in raw
    assert json.loads(raw.decode("utf-8")) == state
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, json.loads(raw)) == []
    assert load_digest_state(path) == state
    assert [item.name for item in journal_dir.iterdir()] == [DIGEST_STATE_FILENAME]

    # Deterministic, idempotent output: same state -> same bytes.
    write_digest_state(path, state)
    assert path.read_bytes() == raw
    assert [item.name for item in journal_dir.iterdir()] == [DIGEST_STATE_FILENAME]


def test_write_creates_parent_directories(journal_dir: Path) -> None:
    path = journal_dir / "state" / "digest" / DIGEST_STATE_FILENAME
    state = _published_state()

    write_digest_state(path, state)

    assert path.is_file()
    assert load_digest_state(path) == state
    assert [item.name for item in path.parent.iterdir()] == [DIGEST_STATE_FILENAME]


def test_write_is_atomic_when_replace_fails(
    journal_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = journal_dir / DIGEST_STATE_FILENAME
    original = _published_state()
    write_digest_state(path, original)
    original_raw = path.read_bytes()
    replacement = empty_digest_state()
    seen: list[str] = []

    def boom(src: Any, dst: Any) -> None:
        seen.extend(item.name for item in journal_dir.iterdir())
        raise OSError("simulated crash before rename")

    monkeypatch.setattr("publisher.digest_state.os.replace", boom)
    with pytest.raises(OSError, match="simulated crash"):
        write_digest_state(path, replacement)

    # The old journal is intact, the temp file was created next to it and cleaned.
    assert path.read_bytes() == original_raw
    assert load_digest_state(path) == original
    assert len(seen) == 2
    assert any(name.startswith(".digest-state-") for name in seen)
    assert [item.name for item in journal_dir.iterdir()] == [DIGEST_STATE_FILENAME]

    monkeypatch.undo()
    write_digest_state(path, replacement)
    assert load_digest_state(path) == replacement


# ---------------------------------------------------------------------------
# Validation on write / load
# ---------------------------------------------------------------------------


def _invalid_states() -> list[Any]:
    def duplicate(state: dict[str, Any]) -> None:
        state["publications"].append(copy.deepcopy(state["publications"][0]))

    return [
        pytest.param(lambda s: s.update(schema_version=2), id="schema-version"),
        pytest.param(lambda s: s.update(schema_version=True), id="schema-version-bool"),
        pytest.param(lambda s: s.update(schema_version="1"), id="schema-version-str"),
        pytest.param(lambda s: s.pop("alerts_sent"), id="missing-alerts-sent"),
        pytest.param(lambda s: s.pop("last_weekly"), id="missing-last-weekly"),
        pytest.param(lambda s: s.update(updated_at=NOW), id="extra-top-level-field"),
        pytest.param(lambda s: s.update(last_weekly="2026-51"), id="bad-last-weekly"),
        pytest.param(lambda s: s.update(last_monthly="2026-13"), id="bad-last-monthly"),
        pytest.param(lambda s: s.update(publications={}), id="publications-not-array"),
        pytest.param(lambda s: s.update(alerts_sent="k"), id="alerts-not-array"),
        pytest.param(lambda s: s["alerts_sent"].extend(["k", "k"]), id="alerts-duplicate"),
        pytest.param(lambda s: s["alerts_sent"].append(""), id="alerts-empty-key"),
        pytest.param(lambda s: s["alerts_sent"].append(7), id="alerts-non-string"),
        pytest.param(
            lambda s: s["publications"][0].update(updated_at=NOW),
            id="extra-publication-field",
        ),
        pytest.param(
            lambda s: s["publications"][0].pop("first_published_at"),
            id="missing-first-published-at",
        ),
        pytest.param(
            lambda s: s["publications"][0].pop("telegram"),
            id="missing-channel-key",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(kind="daily"),
            id="publication-kind-enum",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(period="2026-12"),
            id="weekly-with-month-period",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(kind="monthly"),
            id="monthly-with-week-period",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(status="ok"),
            id="publication-status-enum",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(revision=0),
            id="publication-revision-zero",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(source_sha256="abc"),
            id="publication-sha-short",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(source_sha256="A" * 64),
            id="publication-sha-uppercase",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(first_published_at="yesterday"),
            id="bad-first-published-at",
        ),
        pytest.param(
            lambda s: s["publications"][0]["telegram"].pop("published_at"),
            id="channel-success-missing-published-at",
        ),
        pytest.param(
            lambda s: s["publications"][0]["telegram"].update(published_at="yesterday"),
            id="channel-success-bad-published-at",
        ),
        pytest.param(
            lambda s: s["publications"][0]["telegram"].update(remote_id=123),
            id="channel-success-non-string-remote-id",
        ),
        pytest.param(
            lambda s: s["publications"][0]["telegram"].update(remote_id=""),
            id="channel-success-empty-remote-id",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(facebook={"remote_id": None, "unknown_at": NOW}),
            id="channel-unknown-missing-status",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                facebook={"remote_id": None, "status": "unknown_outcome"}
            ),
            id="channel-unknown-missing-unknown-at",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                facebook={
                    "remote_id": None,
                    "status": "unknown_outcome",
                    "unknown_at": "yesterday",
                }
            ),
            id="channel-unknown-bad-unknown-at",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                facebook={
                    "remote_id": None,
                    "status": "unknown_outcome",
                    "unknown_at": NOW,
                    "error": "timeout",
                }
            ),
            id="channel-unknown-extra-field",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                telegram={"remote_id": None, "published_at": NOW}
            ),
            id="channel-success-null-remote-id",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                telegram={"remote_id": "123", "status": "unknown_outcome", "unknown_at": NOW}
            ),
            id="channel-unknown-non-null-remote-id",
        ),
        pytest.param(
            lambda s: s["publications"][0]["post_publish_changes"].append(
                {"revision": 2, "source_sha256": SHA_B, "observed_at": NOW}
            ),
            id="post-publish-change-missing-alerted",
        ),
        pytest.param(
            lambda s: s["publications"][0]["post_publish_changes"].append(
                {"revision": 2, "source_sha256": "xyz", "observed_at": NOW, "alerted": True}
            ),
            id="post-publish-change-bad-sha",
        ),
        pytest.param(
            lambda s: s["publications"][0]["previous_remote_ids"].append(
                {"revision": 1, "telegram": "123", "facebook": None, "extra": 1}
            ),
            id="previous-remote-ids-extra-field",
        ),
        pytest.param(
            lambda s: s["publications"][0]["previous_remote_ids"].append({"telegram": "123"}),
            id="previous-remote-ids-missing-revision",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": None,
                    "started_at": NOW,
                    "run_id": "run-1",
                    "revision": 1,
                    "source_sha256": SHA_A,
                    "extra": "no",
                }
            ),
            id="in-flight-extra-field",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": None,
                    "started_at": NOW,
                    "run_id": "run-1",
                    "revision": 1,
                }
            ),
            id="in-flight-missing-sha",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "mastodon",
                    "slot": None,
                    "started_at": NOW,
                    "run_id": "run-1",
                    "revision": 1,
                    "source_sha256": SHA_A,
                }
            ),
            id="in-flight-bad-channel",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": "unknown_slot",
                    "started_at": NOW,
                    "run_id": "run-1",
                    "revision": 1,
                    "source_sha256": SHA_A,
                }
            ),
            id="in-flight-bad-slot",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": 5,
                    "started_at": NOW,
                    "run_id": "run-1",
                    "revision": 1,
                    "source_sha256": SHA_A,
                }
            ),
            id="in-flight-slot-not-string-or-null",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": None,
                    "started_at": "yesterday",
                    "run_id": "run-1",
                    "revision": 1,
                    "source_sha256": SHA_A,
                }
            ),
            id="in-flight-bad-started-at",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": None,
                    "started_at": NOW,
                    "run_id": "",
                    "revision": 1,
                    "source_sha256": SHA_A,
                }
            ),
            id="in-flight-empty-run-id",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": None,
                    "started_at": NOW,
                    "run_id": "run-1",
                    "revision": 0,
                    "source_sha256": SHA_A,
                }
            ),
            id="in-flight-revision-zero",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(
                in_flight={
                    "channel": "telegram",
                    "slot": None,
                    "started_at": NOW,
                    "run_id": "run-1",
                    "revision": 1,
                    "source_sha256": "abc",
                }
            ),
            id="in-flight-bad-sha",
        ),
        pytest.param(
            lambda s: s["publications"][0].update(in_flight=None),
            id="in-flight-null",
        ),
        pytest.param(duplicate, id="duplicate-kind-period"),
    ]


@pytest.mark.parametrize("mutate", _invalid_states())
def test_write_rejects_invalid_state_without_touching_existing_file(
    journal_dir: Path, mutate: Callable[[dict[str, Any]], Any]
) -> None:
    path = journal_dir / DIGEST_STATE_FILENAME
    valid = _published_state()
    write_digest_state(path, valid)
    before = path.read_bytes()
    bad = copy.deepcopy(valid)
    mutate(bad)

    with pytest.raises(StateCorrupt) as excinfo:
        write_digest_state(path, bad)

    assert "digest state" in str(excinfo.value)
    assert path.read_bytes() == before
    assert load_digest_state(path) == valid
    assert [item.name for item in journal_dir.iterdir()] == [DIGEST_STATE_FILENAME]


def test_write_accepts_control_post_publish_change_entry(journal_dir: Path) -> None:
    state = _published_state()
    state["publications"][0]["post_publish_changes"].append(
        {"revision": 2, "source_sha256": SHA_B, "observed_at": NOW, "alerted": False}
    )
    path = journal_dir / DIGEST_STATE_FILENAME

    write_digest_state(path, state)

    loaded = load_digest_state(path)
    assert loaded == state
    assert loaded["publications"][0]["post_publish_changes"][0]["alerted"] is False


def test_duplicate_kind_period_is_rejected_on_write_and_load(journal_dir: Path) -> None:
    state = _published_state()
    twin = copy.deepcopy(state["publications"][0])
    twin["revision"] = 2
    state["publications"].append(twin)
    path = journal_dir / DIGEST_STATE_FILENAME

    # Structurally the JSON schema is satisfied; the journal contract is not.
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, state) == []
    with pytest.raises(StateCorrupt, match="duplicate record for weekly 2026-W51"):
        write_digest_state(path, state)
    assert not path.exists()

    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(StateCorrupt, match="duplicate record for weekly 2026-W51"):
        load_digest_state(path)


def test_load_rejects_corrupt_or_invalid_files(journal_dir: Path) -> None:
    path = journal_dir / DIGEST_STATE_FILENAME

    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StateCorrupt, match="not valid JSON"):
        load_digest_state(path)

    path.write_text("[]", encoding="utf-8")
    with pytest.raises(StateCorrupt, match="not a JSON object"):
        load_digest_state(path)

    path.write_text('{"schema_version": 1}', encoding="utf-8")
    with pytest.raises(StateCorrupt, match="digest state schema"):
        load_digest_state(path)

    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(StateCorrupt, match="unreadable"):
        load_digest_state(path)

    path.write_text(json.dumps(_published_state()), encoding="utf-8")
    assert load_digest_state(path)["last_weekly"] == "2026-W51"

    # A directory where the journal file is expected is corrupt, not "missing".
    directory = journal_dir / "as-dir"
    directory.mkdir()
    with pytest.raises(StateCorrupt):
        load_digest_state(directory)


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------


def test_find_publication_matches_kind_and_period_and_returns_live_record() -> None:
    state = _published_state()
    assert find_publication(state, "weekly", "2026-W51") is state["publications"][0]
    assert find_publication(state, "weekly", "2026-W52") is None
    assert find_publication(state, "monthly", "2026-12") is None

    monthly = ensure_publication(
        state,
        kind="monthly",
        period="2026-12",
        revision=1,
        source_sha256=SHA_B,
        now_iso=NOW,
    )
    assert find_publication(state, "monthly", "2026-12") is monthly
    assert find_publication(state, "weekly", "2026-W51") is state["publications"][0]
    assert find_publication(state, "monthly", "2026-11") is None

    found = find_publication(state, "weekly", "2026-W51")
    assert found is not None
    found["status"] = "partial"
    assert state["publications"][0]["status"] == "partial"

    assert find_publication({}, "weekly", "2026-W51") is None
    assert find_publication({"publications": "broken"}, "weekly", "2026-W51") is None


# ---------------------------------------------------------------------------
# ensure_publication: create / match / mismatch policy
# ---------------------------------------------------------------------------


def test_ensure_publication_creates_partial_record_and_persists(journal_dir: Path) -> None:
    state = empty_digest_state()

    record = ensure_publication(
        state,
        kind="weekly",
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW,
    )

    assert record == {
        "kind": "weekly",
        "period": "2026-W51",
        "revision": 1,
        "source_sha256": SHA_A,
        "status": "partial",
        "telegram": None,
        "facebook": None,
        "first_published_at": None,
        "post_publish_changes": [],
        "previous_remote_ids": [],
    }
    assert state["publications"] == [record]
    assert record is state["publications"][0]
    assert record is find_publication(state, "weekly", "2026-W51")
    assert "created_at" not in record and "updated_at" not in record
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, state) == []
    path = journal_dir / DIGEST_STATE_FILENAME
    write_digest_state(path, state)
    assert load_digest_state(path) == state

    # Repeat with the same revision/SHA: same record, no duplicate reset.
    record["telegram"] = {"remote_id": "123", "published_at": PUBLISHED_AT}
    record["status"] = "partial"
    again = ensure_publication(
        state,
        kind="weekly",
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso="2026-12-22T09:00:00+02:00",
    )
    assert again is record
    assert len(state["publications"]) == 1
    assert again["telegram"] == {"remote_id": "123", "published_at": PUBLISHED_AT}


def test_ensure_publication_supports_iso_week_53_and_monthly_periods() -> None:
    state = empty_digest_state()
    weekly = ensure_publication(
        state,
        kind="weekly",
        period="2026-W53",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW,
    )
    monthly = ensure_publication(
        state,
        kind="monthly",
        period="2026-12",
        revision=2,
        source_sha256=SHA_B,
        now_iso=NOW,
    )

    assert weekly["period"] == "2026-W53"
    assert monthly["kind"] == "monthly"
    assert len(state["publications"]) == 2
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, state) == []


def test_ensure_publication_never_overwrites_a_different_revision_or_sha() -> None:
    state = _published_state()
    record = find_publication(state, "weekly", "2026-W51")
    assert record is not None
    snapshot = copy.deepcopy(state)

    # Same identity -> the published record itself, untouched.
    same = ensure_publication(
        state,
        kind="weekly",
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW,
    )
    assert same is record
    assert state == snapshot

    # Different revision: existing record returned unchanged, caller decides.
    for revision, sha in ((2, SHA_A), (1, SHA_B), (2, SHA_B)):
        existing = ensure_publication(
            state,
            kind="weekly",
            period="2026-W51",
            revision=revision,
            source_sha256=sha,
            now_iso=NOW,
        )
        assert existing is record
        assert existing["revision"] == 1
        assert existing["source_sha256"] == SHA_A
        assert existing["status"] == "published"
        assert existing["post_publish_changes"] == []
        assert existing["previous_remote_ids"] == []
        assert len(state["publications"]) == 1
        assert state == snapshot

    # The caller can now record the change itself; ensure never did it silently.
    record["post_publish_changes"].append(
        {"revision": 2, "source_sha256": SHA_B, "observed_at": NOW, "alerted": True}
    )
    assert len(state["publications"][0]["post_publish_changes"]) == 1
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, state) == []


def test_ensure_publication_mismatch_on_partial_record_keeps_channel_state() -> None:
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind="monthly",
        period="2026-11",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW,
    )
    record["telegram"] = {"remote_id": "777", "published_at": PUBLISHED_AT}
    record["first_published_at"] = PUBLISHED_AT
    snapshot = copy.deepcopy(state)

    existing = ensure_publication(
        state,
        kind="monthly",
        period="2026-11",
        revision=2,
        source_sha256=SHA_B,
        now_iso=NOW,
    )

    assert existing is record
    assert existing["status"] == "partial"
    assert existing["telegram"] == {"remote_id": "777", "published_at": PUBLISHED_AT}
    assert existing["facebook"] is None
    assert existing["revision"] == 1
    assert state == snapshot


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"kind": "daily"}, id="bad-kind"),
        pytest.param({"kind": "monthly"}, id="week-period-for-monthly"),
        pytest.param({"period": "2026-12"}, id="month-period-for-weekly"),
        pytest.param({"period": "2026-13"}, id="month-13"),
        pytest.param({"period": "2026-W54"}, id="week-54"),
        pytest.param({"period": "2025-W53"}, id="inexistent-iso-week-53"),
        pytest.param({"revision": 0}, id="revision-zero"),
        pytest.param({"revision": -1}, id="revision-negative"),
        pytest.param({"revision": True}, id="revision-bool"),
        pytest.param({"revision": 1.0}, id="revision-float"),
        pytest.param({"source_sha256": "abc"}, id="sha-short"),
        pytest.param({"source_sha256": "A" * 64}, id="sha-uppercase"),
        pytest.param({"source_sha256": "g" * 64}, id="sha-non-hex"),
        pytest.param({"now_iso": "not-a-date"}, id="now-iso-garbage"),
        pytest.param({"now_iso": ""}, id="now-iso-empty"),
    ],
)
def test_ensure_publication_rejects_bad_arguments_without_mutating_state(
    overrides: dict[str, Any],
) -> None:
    state = empty_digest_state()
    args: dict[str, Any] = {
        "kind": "weekly",
        "period": "2026-W51",
        "revision": 1,
        "source_sha256": SHA_A,
        "now_iso": NOW,
    }
    args.update(overrides)
    kind: str = args.pop("kind")
    period: str = args.pop("period")

    with pytest.raises(ValueError):
        ensure_publication(state, kind=kind, period=period, **args)

    assert state == empty_digest_state()


# ---------------------------------------------------------------------------
# Channel result shapes: published / partial / unknown_outcome
# ---------------------------------------------------------------------------


def test_partial_and_unknown_outcome_channels_roundtrip(journal_dir: Path) -> None:
    state = empty_digest_state()
    weekly = ensure_publication(
        state,
        kind="weekly",
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW,
    )
    weekly.update(
        status="partial",
        telegram={"remote_id": "123", "published_at": PUBLISHED_AT},
        facebook={
            "remote_id": None,
            "status": "unknown_outcome",
            "unknown_at": "2026-12-22T08:33:00+02:00",
        },
        first_published_at=PUBLISHED_AT,
    )
    monthly = ensure_publication(
        state,
        kind="monthly",
        period="2026-12",
        revision=4,
        source_sha256=SHA_B,
        now_iso=NOW,
    )
    monthly.update(
        status="unknown_outcome",
        telegram={
            "remote_id": None,
            "status": "unknown_outcome",
            "unknown_at": "2027-01-01T09:31:00+02:00",
        },
        facebook=None,
        first_published_at=None,
        post_publish_changes=[],
        previous_remote_ids=[{"revision": 3, "telegram": "100", "facebook": "200"}],
    )
    state["last_monthly"] = None
    add_alert_key(state, "digest:monthly:2026-12:unknown-outcome")
    path = journal_dir / DIGEST_STATE_FILENAME

    write_digest_state(path, state)
    loaded = load_digest_state(path)

    assert loaded == state
    weekly_loaded = find_publication(loaded, "weekly", "2026-W51")
    assert weekly_loaded is not None
    assert weekly_loaded["telegram"] == {"remote_id": "123", "published_at": PUBLISHED_AT}
    assert weekly_loaded["facebook"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": "2026-12-22T08:33:00+02:00",
    }
    monthly_loaded = find_publication(loaded, "monthly", "2026-12")
    assert monthly_loaded is not None
    assert monthly_loaded["status"] == "unknown_outcome"
    assert monthly_loaded["facebook"] is None
    assert monthly_loaded["telegram"]["remote_id"] is None
    assert monthly_loaded["previous_remote_ids"] == [
        {"revision": 3, "telegram": "100", "facebook": "200"}
    ]
    assert alert_key_sent(loaded, "digest:monthly:2026-12:unknown-outcome")


def test_partial_channel_catchup_keeps_existing_channel(journal_dir: Path) -> None:
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind="weekly",
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW,
    )
    record.update(
        status="partial",
        telegram={"remote_id": "123", "published_at": PUBLISHED_AT},
        first_published_at=PUBLISHED_AT,
    )
    path = journal_dir / DIGEST_STATE_FILENAME
    write_digest_state(path, state)

    # Next run: same identity, only Facebook is missing.
    loaded = load_digest_state(path)
    existing = ensure_publication(
        loaded,
        kind="weekly",
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso="2026-12-22T10:00:00+02:00",
    )
    assert existing["telegram"] == {"remote_id": "123", "published_at": PUBLISHED_AT}
    assert existing["facebook"] is None
    existing["facebook"] = {"remote_id": "456", "published_at": "2026-12-22T10:01:00+02:00"}
    existing["status"] = "published"
    loaded["last_weekly"] = "2026-W51"
    write_digest_state(path, loaded)

    final = load_digest_state(path)
    assert final["last_weekly"] == "2026-W51"
    assert find_publication(final, "weekly", "2026-W51") == existing
    assert existing["status"] == "published"


# ---------------------------------------------------------------------------
# Alert dedup keys
# ---------------------------------------------------------------------------


def test_alert_key_helpers_are_idempotent_and_persist(journal_dir: Path) -> None:
    state = empty_digest_state()
    key = "digest:weekly:2026-W51:post-publish:r2"
    other = "digest:weekly:2026-W51:unknown-outcome"

    assert alert_key_sent(state, key) is False
    add_alert_key(state, key)
    add_alert_key(state, key)
    assert alert_key_sent(state, key) is True
    assert alert_key_sent(state, other) is False
    assert state["alerts_sent"] == [key]

    add_alert_key(state, other)
    add_alert_key(state, other)
    assert state["alerts_sent"] == [key, other]

    path = journal_dir / DIGEST_STATE_FILENAME
    write_digest_state(path, state)
    loaded = load_digest_state(path)
    assert loaded["alerts_sent"] == [key, other]
    assert alert_key_sent(loaded, key) is True
    assert alert_key_sent(loaded, "missing") is False
    assert alert_key_sent({}, key) is False

    with pytest.raises(ValueError):
        add_alert_key(state, "")
    broken = {"alerts_sent": "not-an-array"}
    with pytest.raises(StateCorrupt):
        add_alert_key(broken, key)


def test_telegram_series_state_v1_roundtrip_and_previous_ids(journal_dir: Path) -> None:
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind="weekly",
        period="2026-W51",
        revision=2,
        source_sha256=SHA_B,
        now_iso=NOW,
    )
    record.update(
        status="published",
        telegram={
            "status": "published",
            "remote_id": "201",
            "published_at": PUBLISHED_AT,
            "unknown_at": None,
            "posts": {
                "summary": {"remote_id": "201", "published_at": PUBLISHED_AT},
                "gpv": {"remote_id": "202", "published_at": PUBLISHED_AT},
                "outages": {"remote_id": "203", "published_at": PUBLISHED_AT},
                "okrugs": {"remote_id": "204", "published_at": PUBLISHED_AT},
            },
        },
        facebook={"remote_id": "fb-1", "published_at": PUBLISHED_AT},
        first_published_at=PUBLISHED_AT,
        previous_remote_ids=[
            {
                "revision": 1,
                "telegram": {
                    "summary": "101",
                    "gpv": "102",
                    "outages": "103",
                    "okrugs": "104",
                },
                "facebook": "fb-0",
            }
        ],
    )
    state["last_weekly"] = "2026-W51"
    path = journal_dir / DIGEST_STATE_FILENAME
    write_digest_state(path, state)
    assert load_digest_state(path) == state

    # Partial series with unknown_outcome slot is also valid.
    partial = copy.deepcopy(state)
    partial["publications"][0]["status"] = "unknown_outcome"
    partial["publications"][0]["telegram"]["status"] = "unknown_outcome"
    partial["publications"][0]["telegram"]["posts"]["gpv"] = {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": PUBLISHED_AT,
    }
    partial["publications"][0]["telegram"]["posts"]["outages"] = None
    partial["publications"][0]["telegram"]["posts"]["okrugs"] = None
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, partial) == []

    # Optional gpv_followup slot (Post 2 overflow text post) roundtrips and archives.
    with_followup = copy.deepcopy(state)
    with_followup["publications"][0]["telegram"]["posts"]["gpv_followup"] = {
        "remote_id": "202b",
        "published_at": PUBLISHED_AT,
    }
    with_followup["publications"][0]["previous_remote_ids"][0]["telegram"]["gpv_followup"] = "102b"
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, with_followup) == []
    write_digest_state(path, with_followup)
    assert load_digest_state(path) == with_followup


def test_in_flight_intent_is_additive_optional_and_roundtrips(journal_dir: Path) -> None:
    path = journal_dir / DIGEST_STATE_FILENAME
    old_w51 = _published_state()
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, old_w51) == []
    assert "in_flight" not in old_w51["publications"][0]
    write_digest_state(path, old_w51)
    assert load_digest_state(path) == old_w51
    assert old_w51["schema_version"] == 1

    base_intent = {
        "channel": "telegram",
        "slot": None,
        "started_at": NOW,
        "run_id": "20261225T174000Z-test",
        "revision": 2,
        "source_sha256": SHA_B,
    }
    single_telegram = copy.deepcopy(old_w51)
    single_telegram["publications"][0]["in_flight"] = dict(base_intent)
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, single_telegram) == []
    write_digest_state(path, single_telegram)
    assert load_digest_state(path) == single_telegram

    single_facebook = copy.deepcopy(old_w51)
    single_facebook["publications"][0]["in_flight"] = {
        **base_intent,
        "channel": "facebook",
    }
    write_digest_state(path, single_facebook)
    assert load_digest_state(path) == single_facebook

    series = copy.deepcopy(old_w51)
    series["publications"][0]["telegram"] = {
        "status": "partial",
        "remote_id": "101",
        "published_at": None,
        "unknown_at": None,
        "posts": {
            "summary": {"remote_id": "101", "published_at": PUBLISHED_AT},
            "gpv": None,
            "outages": None,
            "okrugs": None,
        },
    }
    series["publications"][0]["status"] = "partial"
    series["publications"][0]["in_flight"] = {
        **base_intent,
        "slot": "gpv_followup",
    }
    assert SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, series) == []
    write_digest_state(path, series)
    assert load_digest_state(path) == series
