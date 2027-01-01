"""Tests for automated subqueue mass-change announcements.

Traceability: REQ-SRC-009, REQ-OPS-011
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from publisher.canonical import sha256_of_dataset
from publisher.cli import main as cli_main
from publisher.errors import PublisherError
from publisher.facebook_client import FacebookUnknownOutcome
from publisher.source import FixtureFetcher
from publisher.subqueue_changes_materials import (
    build_batches,
    mass_change_key,
)
from publisher.subqueue_changes_runner import run_subqueue_changes
from publisher.subqueue_changes_source import (
    SUBQUEUE_CHANGES_KEY,
    SUBQUEUE_CHANGES_PATH,
    SubqueueChangesSource,
)
from publisher.subqueue_changes_state import (
    SUBQUEUE_CHANGES_STATE_FILENAME,
    load_subqueue_changes_state,
    write_subqueue_changes_state,
)
from publisher.telegram_client import TelegramUnknownOutcome
from publisher.telegram_materials import TELEGRAM_TEXT_LIMIT, visible_len
from publisher.timectx import KYIV

NOW = datetime(2027, 1, 2, 10, 0, tzinfo=KYIV)


def _sample_changes(
    *,
    status: str = "ok",
    mass_changes: list[dict[str, Any]] | None = None,
    items: list[dict[str, Any]] | None = None,
    latest_reference_version: str | None = "2027-01-02",
) -> dict[str, Any]:
    default_mass = [
        {
            "reference_version": "2027-01-02",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "settlement_id": "UA68040390100055340",
            "settlement": "с. Вербородинці",
            "old_subqueues": ["2.1"],
            "new_subqueues": ["3.1"],
            "changed_count": 96,
            "total_addresses": 96,
        },
        {
            "reference_version": "2027-01-02",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "settlement_id": "UA68040390010084208",
            "settlement": "м. Старокостянтинів",
            "old_subqueues": ["6.2"],
            "new_subqueues": ["5.2"],
            "changed_count": 49,
            "total_addresses": 8000,
        },
    ]
    default_items = [
        {
            "change_id": f"chg-{idx}",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "reference_version": "2027-01-02",
            "previous_reference_version": "2026-12-29",
            "change_type": "subqueue_changed",
            "settlement_id": "UA68040390010084208",
            "settlement": "м. Старокостянтинів",
            "street_id": "st-00000001",
            "street": "вул. Старомлинська",
            "house": str(idx + 1),
            "old_subqueues": ["6.2"],
            "new_subqueues": ["5.2"],
        }
        for idx in range(49)
    ]
    return {
        "schema_version": "1.0",
        "status": status,
        "community_id": "starokostiantyniv",
        "generated_at": "2027-01-02T03:48:05+02:00",
        "latest_reference_version": latest_reference_version,
        "retention_policy": {
            "window_days": 30,
            "pinned_latest_batch_if_stale": True,
        },
        "summary": {
            "total_events": len(items if items is not None else default_items),
            "subqueue_changed": len(items if items is not None else default_items),
            "added": 0,
            "removed": 0,
            "street_renamed": 0,
            "mass_changes": default_mass if mass_changes is None else mass_changes,
        },
        "items": default_items if items is None else items,
    }


def _manifest_for(
    payload: dict[str, Any],
    *,
    data_contract: dict[str, int] | None = None,
    entry_path: str = SUBQUEUE_CHANGES_PATH,
    entry_status: str | None = None,
    entry_sha: str | None = None,
    include_entry: bool = True,
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": "2027-01-02T03:48:10+02:00",
        "datasets": {},
    }
    if data_contract is not None:
        manifest["data_contract"] = data_contract
    if include_entry:
        manifest["datasets"][SUBQUEUE_CHANGES_KEY] = {
            "path": entry_path,
            "schema_version": "1.0",
            "sha256": entry_sha if entry_sha is not None else sha256_of_dataset(payload),
            "generated_at": "2027-01-02T03:48:05+02:00",
            "date": None,
            "status": entry_status if entry_status is not None else payload["status"],
        }
    return manifest


def _write_fixture(
    root: Path,
    payload: dict[str, Any],
    manifest: dict[str, Any] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    mf = manifest if manifest is not None else _manifest_for(payload)
    (root / "manifest.json").write_text(json.dumps(mf, ensure_ascii=False), encoding="utf-8")
    (root / "subqueues-changes.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    return root


class _FakeTelegram:
    def __init__(self, *, fail: Exception | None = None) -> None:
        self.messages: list[str] = []
        self.fail = fail
        self._next_id = 100

    def send_message(self, text: str, *, disable_notification: bool = False) -> str:
        if self.fail is not None:
            raise self.fail
        self._next_id += 1
        self.messages.append(text)
        return str(self._next_id)

    def edit_message(self, remote_id: str, text: str) -> None:
        raise NotImplementedError

    def send_photo(
        self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
    ) -> str:
        raise NotImplementedError

    def edit_caption(self, remote_id: str, caption: str) -> None:
        raise NotImplementedError

    def pin_message(self, remote_id: str) -> None:
        raise NotImplementedError

    def delete_message(self, remote_id: str) -> None:
        raise NotImplementedError


class _FakeFacebook:
    def __init__(self, *, fail: Exception | None = None) -> None:
        self.posts: list[tuple[str, list[str]]] = []
        self.fail = fail
        self._next_id = 200

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        raise NotImplementedError

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        if self.fail is not None:
            raise self.fail
        self._next_id += 1
        self.posts.append((message, photo_ids))
        return f"fb_{self._next_id}"

    def edit_post(self, post_id: str, message: str) -> None:
        raise NotImplementedError

    def delete_post(self, post_id: str) -> None:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Source verification tests (REQ-SRC-009)
# --------------------------------------------------------------------------- #
def test_source_accepts_valid_contract_1_5_and_rejects_bad_major(tmp_path: Path) -> None:
    payload = _sample_changes()
    fx = _write_fixture(
        tmp_path / "ok",
        payload,
        _manifest_for(payload, data_contract={"major": 1, "minor": 5}),
    )
    res = SubqueueChangesSource(FixtureFetcher(fx)).fetch()
    assert res.integrity_ok
    assert res.data_contract is not None
    assert res.data_contract.major == 1
    assert res.data_contract.minor == 5

    fx_bad = _write_fixture(
        tmp_path / "bad_major",
        payload,
        _manifest_for(payload, data_contract={"major": 2, "minor": 0}),
    )
    res_bad = SubqueueChangesSource(FixtureFetcher(fx_bad)).fetch()
    assert not res_bad.integrity_ok
    assert res_bad.error is not None
    assert "major=2" in res_bad.error


def test_source_rejects_missing_path_schema_status_and_sha(tmp_path: Path) -> None:
    payload = _sample_changes()

    fx_missing = _write_fixture(
        tmp_path / "missing", payload, _manifest_for(payload, include_entry=False)
    )
    assert SubqueueChangesSource(FixtureFetcher(fx_missing)).fetch().error == "missing_in_manifest"

    fx_path = _write_fixture(
        tmp_path / "path", payload, _manifest_for(payload, entry_path="data/wrong.json")
    )
    assert (SubqueueChangesSource(FixtureFetcher(fx_path)).fetch().error or "").startswith(
        "path_mismatch"
    )

    bad_payload = dict(payload)
    bad_payload.pop("retention_policy")
    fx_schema = _write_fixture(tmp_path / "schema", bad_payload)
    assert (SubqueueChangesSource(FixtureFetcher(fx_schema)).fetch().error or "").startswith(
        "schema:"
    )

    fx_status = _write_fixture(
        tmp_path / "status", payload, _manifest_for(payload, entry_status="stale")
    )
    assert (SubqueueChangesSource(FixtureFetcher(fx_status)).fetch().error or "").startswith(
        "status_mismatch"
    )

    fx_sha = _write_fixture(tmp_path / "sha", payload, _manifest_for(payload, entry_sha="0" * 64))
    assert SubqueueChangesSource(FixtureFetcher(fx_sha)).fetch().error == "sha_mismatch"


def test_runner_waiting_is_quiet_and_stale_alerts(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    alert = _FakeTelegram()

    waiting_payload = _sample_changes(status="waiting", mass_changes=[], items=[])
    fx_wait = _write_fixture(tmp_path / "wait", waiting_payload)
    wait_res = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx_wait)),
        now=NOW,
        alert_client=alert,
    )
    assert wait_res.exit_code == 0
    assert wait_res.report["result"] == "skipped"
    assert alert.messages == []

    stale_payload = _sample_changes(status="stale", mass_changes=[], items=[])
    fx_stale = _write_fixture(tmp_path / "stale", stale_payload)
    stale_res = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx_stale)),
        now=NOW,
        alert_client=alert,
    )
    assert stale_res.exit_code == 1
    assert stale_res.report["result"] == "failed"
    assert len(alert.messages) == 1

    # Repeating the same stale status is deduped.
    stale_res_2 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx_stale)),
        now=NOW,
        alert_client=alert,
    )
    assert stale_res_2.exit_code == 1
    assert len(alert.messages) == 1


# --------------------------------------------------------------------------- #
# Materials formatting tests (REQ-OPS-011)
# --------------------------------------------------------------------------- #
def test_materials_full_partial_streets_overflow_and_escaping() -> None:
    items = [
        {
            "change_id": f"st-{idx}",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "reference_version": "2027-01-02",
            "previous_reference_version": "2026-12-29",
            "change_type": "subqueue_changed",
            "settlement_id": "UA_CITY",
            "settlement": "м. Тест <1>",
            "street_id": f"st-0000000{idx}",
            "street": f"вул. Вулиця-{idx}",
            "house": "1",
            "old_subqueues": ["1.2", "1.1"],
            "new_subqueues": ["2.1"],
        }
        for idx in range(7)
    ]
    mass = [
        {
            "reference_version": "2027-01-02",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "settlement_id": "UA_FULL",
            "settlement": "с. Вербородинці",
            "old_subqueues": ["2.1"],
            "new_subqueues": ["3.1"],
            "changed_count": 96,
            "total_addresses": 96,
        },
        {
            "reference_version": "2027-01-02",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "settlement_id": "UA_CITY",
            "settlement": "м. Тест <1>",
            "old_subqueues": ["1.2", "1.1"],
            "new_subqueues": ["2.1"],
            "changed_count": 12,
            "total_addresses": 500,
        },
        {
            "reference_version": "2027-01-02",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "settlement_id": "UA_NOITEMS",
            "settlement": "с. Безвулиць",
            "old_subqueues": ["4.1"],
            "new_subqueues": ["4.2"],
            "changed_count": 10,
            "total_addresses": 40,
        },
    ]
    payload = _sample_changes(mass_changes=mass, items=items)
    batches, skipped = build_batches(payload, known_keys=set(), min_reference_version="2027-01-01")
    assert skipped == []
    assert len(batches) == 1
    tg = batches[0].telegram_text
    fb = batches[0].facebook_text

    assert "с. Вербородинці (увесь н.п., 96/96): <b>2.1 → 3.1</b>" in tg
    assert "м. Тест &lt;1&gt;" in tg
    assert "м. Тест <1>" in fb
    assert "1.1, 1.2 → 2.1" in tg
    assert "та ще 2 вул." in tg
    assert "с. Безвулиць (10/40 адр.)" in tg
    assert visible_len(tg) <= TELEGRAM_TEXT_LIMIT


def test_materials_telegram_limit_truncates_with_overflow() -> None:
    mass = [
        {
            "reference_version": "2027-01-02",
            "detected_at": "2027-01-02T03:48:05+02:00",
            "settlement_id": f"UA_{idx:03d}",
            "settlement": f"с. ДовгаНазваНаселеногоПункту_{idx:03d}",
            "old_subqueues": ["2.1"],
            "new_subqueues": ["3.1"],
            "changed_count": 20,
            "total_addresses": 20,
        }
        for idx in range(120)
    ]
    payload = _sample_changes(mass_changes=mass, items=[])
    batches, _ = build_batches(payload, known_keys=set(), min_reference_version="2027-01-01")
    assert len(batches) == 1
    tg = batches[0].telegram_text
    assert visible_len(tg) <= TELEGRAM_TEXT_LIMIT
    assert "та ще " in tg


# --------------------------------------------------------------------------- #
# Deduplication, bootstrap cutoff, retry, unknown_outcome, corrupt state
# --------------------------------------------------------------------------- #
def test_dedup_by_group_key_not_file_sha_and_new_settlement_posts_only_unseen(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    tg = _FakeTelegram()
    fb = _FakeFacebook()

    p1 = _sample_changes()
    fx1 = _write_fixture(tmp_path / "fx1", p1)
    r1 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx1)),
        now=NOW,
        telegram_client=tg,
        facebook_client=fb,
    )
    assert r1.exit_code == 0
    assert r1.report["result"] == "ok"
    assert len(tg.messages) == 1
    assert len(fb.posts) == 1
    assert fb.posts[0][1] == []

    # File SHA-256 changes because an unrelated 'added' item appears; no repost!
    p2 = _sample_changes(
        items=[
            *p1["items"],
            {
                "change_id": "chg-unrelated",
                "detected_at": "2027-01-02T04:00:00+02:00",
                "reference_version": "2027-01-02",
                "previous_reference_version": "2026-12-29",
                "change_type": "added",
                "settlement_id": "UA_OTHER",
                "settlement": "с. Інше",
                "street_id": "st-abcdef12",
                "street": "вул. Нова",
                "house": "1",
                "old_subqueues": [],
                "new_subqueues": ["1.1"],
            },
        ]
    )
    assert sha256_of_dataset(p2) != sha256_of_dataset(p1)
    fx2 = _write_fixture(tmp_path / "fx2", p2)
    r2 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx2)),
        now=NOW,
        telegram_client=tg,
        facebook_client=fb,
    )
    assert r2.exit_code == 0
    assert r2.report["result"] == "skipped"
    assert len(tg.messages) == 1
    assert len(fb.posts) == 1

    # Add a brand-new settlement to the same reference_version: only it is posted.
    new_entry = {
        "reference_version": "2027-01-02",
        "detected_at": "2027-01-02T12:00:00+02:00",
        "settlement_id": "UA68040390140039734",
        "settlement": "с. Гнатки",
        "old_subqueues": ["2.1"],
        "new_subqueues": ["3.1"],
        "changed_count": 76,
        "total_addresses": 76,
    }
    p3 = _sample_changes(mass_changes=[*p1["summary"]["mass_changes"], new_entry])
    fx3 = _write_fixture(tmp_path / "fx3", p3)
    r3 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx3)),
        now=NOW,
        telegram_client=tg,
        facebook_client=fb,
    )
    assert r3.exit_code == 0
    assert len(tg.messages) == 2
    assert "с. Гнатки" in tg.messages[1]
    assert "с. Вербородинці" not in tg.messages[1]
    assert len(fb.posts) == 2
    assert mass_change_key(new_entry) in r3.report["items"][0]["item_keys"]


def test_bootstrap_cutoff_skips_december_unless_targeted_or_forced(tmp_path: Path) -> None:
    dec_entry = {
        "reference_version": "2026-12-22",
        "detected_at": "2026-12-22T14:48:05+02:00",
        "settlement_id": "UA68040390100055340",
        "settlement": "с. Вербородинці",
        "old_subqueues": ["2.1"],
        "new_subqueues": ["3.1"],
        "changed_count": 96,
        "total_addresses": 96,
    }
    payload = _sample_changes(
        mass_changes=[dec_entry], items=[], latest_reference_version="2026-12-29"
    )
    fx = _write_fixture(tmp_path / "fx", payload)
    state_dir = tmp_path / "state"
    tg = _FakeTelegram()

    r_auto = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx)),
        now=NOW,
        telegram_client=tg,
    )
    assert r_auto.exit_code == 0
    assert r_auto.report["result"] == "skipped"
    assert r_auto.report["skipped_bootstrap_versions"] == ["2026-12-22"]
    assert tg.messages == []

    r_targeted = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx)),
        now=NOW,
        reference_version="2026-12-22",
        telegram_client=tg,
    )
    assert r_targeted.exit_code == 0
    assert r_targeted.report["result"] == "ok"
    assert len(tg.messages) == 1
    assert "22.12.2026" in tg.messages[0]


def test_partial_channel_failure_retries_only_missing_channel(tmp_path: Path) -> None:
    payload = _sample_changes()
    fx = _write_fixture(tmp_path / "fx", payload)
    state_dir = tmp_path / "state"
    tg = _FakeTelegram()
    fb_fail = _FakeFacebook(fail=PublisherError("rate limit"))
    alert = _FakeTelegram()

    r1 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx)),
        now=NOW,
        telegram_client=tg,
        facebook_client=fb_fail,
        alert_client=alert,
    )
    assert r1.exit_code == 1
    assert len(tg.messages) == 1
    assert len(alert.messages) == 1
    state = load_subqueue_changes_state(state_dir / SUBQUEUE_CHANGES_STATE_FILENAME)
    assert state["publications"][0]["status"] == "partial"
    assert state["publications"][0]["telegram"] is not None
    assert state["publications"][0]["facebook"] is None

    # Next run with healthy Facebook retries ONLY Facebook (even if source changes).
    empty_payload = _sample_changes(mass_changes=[], items=[])
    fx2 = _write_fixture(tmp_path / "fx2", empty_payload)
    fb_ok = _FakeFacebook()
    r2 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx2)),
        now=NOW,
        telegram_client=tg,
        facebook_client=fb_ok,
        alert_client=alert,
    )
    assert r2.exit_code == 0
    assert len(tg.messages) == 1
    assert len(fb_ok.posts) == 1
    assert fb_ok.posts[0][0] == state["publications"][0]["messages"]["facebook"]
    state2 = load_subqueue_changes_state(state_dir / SUBQUEUE_CHANGES_STATE_FILENAME)
    assert state2["publications"][0]["status"] == "published"


def test_unknown_outcome_and_inflight_recovery_never_resend(tmp_path: Path) -> None:
    payload = _sample_changes()
    fx = _write_fixture(tmp_path / "fx", payload)
    state_dir = tmp_path / "state"
    tg_unknown = _FakeTelegram(fail=TelegramUnknownOutcome("timeout"))
    fb_unknown = _FakeFacebook(fail=FacebookUnknownOutcome("reset"))
    alert = _FakeTelegram()

    r1 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx)),
        now=NOW,
        telegram_client=tg_unknown,
        facebook_client=fb_unknown,
        alert_client=alert,
    )
    assert r1.exit_code == 1
    assert r1.report["result"] == "failed"
    assert len(alert.messages) == 2

    # Subsequent run with healthy clients must NOT resend.
    tg_ok = _FakeTelegram()
    fb_ok = _FakeFacebook()
    r2 = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx)),
        now=NOW,
        telegram_client=tg_ok,
        facebook_client=fb_ok,
        alert_client=alert,
    )
    assert r2.exit_code == 0
    assert r2.report["result"] == "skipped"
    assert tg_ok.messages == []
    assert fb_ok.posts == []

    # Simulate an unresolved write-ahead in_flight intent on startup.
    state_dir_2 = tmp_path / "state2"
    state_path_2 = state_dir_2 / SUBQUEUE_CHANGES_STATE_FILENAME
    write_subqueue_changes_state(
        state_path_2,
        {
            "schema_version": 1,
            "last_reference_version": None,
            "alerts_sent": [],
            "publications": [
                {
                    "batch_id": "2027-01-02:abcdef123456",
                    "reference_version": "2027-01-02",
                    "item_keys": ["2027-01-02|UA1|2.1>3.1"],
                    "source_sha256": "a" * 64,
                    "status": "partial",
                    "messages": {"telegram": "tg", "facebook": "fb"},
                    "telegram": None,
                    "facebook": None,
                    "first_published_at": None,
                    "in_flight": {
                        "channel": "telegram",
                        "started_at": "2027-01-02T09:00:00+02:00",
                        "run_id": "prior",
                        "batch_id": "2027-01-02:abcdef123456",
                        "source_sha256": "a" * 64,
                    },
                }
            ],
        },
    )
    alert_2 = _FakeTelegram()
    r3 = run_subqueue_changes(
        state_dir=state_dir_2,
        source=SubqueueChangesSource(FixtureFetcher(fx)),
        now=NOW,
        telegram_client=_FakeTelegram(),
        alert_client=alert_2,
    )
    assert r3.exit_code == 1
    recovered = load_subqueue_changes_state(state_path_2)
    assert recovered["publications"][0]["status"] == "unknown_outcome"
    assert "in_flight" not in recovered["publications"][0]
    assert len(alert_2.messages) == 1


def test_corrupt_state_fails_closed_with_alert(tmp_path: Path) -> None:
    payload = _sample_changes()
    fx = _write_fixture(tmp_path / "fx", payload)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    (state_dir / SUBQUEUE_CHANGES_STATE_FILENAME).write_text("{broken json", encoding="utf-8")
    tg = _FakeTelegram()
    alert = _FakeTelegram()

    res = run_subqueue_changes(
        state_dir=state_dir,
        source=SubqueueChangesSource(FixtureFetcher(fx)),
        now=NOW,
        telegram_client=tg,
        alert_client=alert,
    )
    assert res.exit_code == 1
    assert res.report["result"] == "failed"
    assert tg.messages == []
    assert len(alert.messages) == 1


def test_cli_dry_run_with_fixtures_writes_no_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _sample_changes()
    fx = _write_fixture(tmp_path / "fx", payload)
    state_dir = tmp_path / "state"
    report_path = tmp_path / "report.json"
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("FACEBOOK_ENABLED", raising=False)

    code = cli_main(
        [
            "subqueue-changes",
            "--dry-run",
            "--fixtures",
            str(fx),
            "--state-dir",
            str(state_dir),
            "--report-out",
            str(report_path),
        ]
    )
    assert code == 0
    assert not (state_dir / SUBQUEUE_CHANGES_STATE_FILENAME).exists()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["result"] == "dry_run"
    assert len(report["items"]) == 1
    assert report["items"][0]["would_publish"] is True
    assert "с. Вербородинці" in report["items"][0]["messages"]["telegram"]
