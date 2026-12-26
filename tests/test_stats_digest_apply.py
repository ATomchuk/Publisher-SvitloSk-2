"""Apply/state-machine tests for the stats-digest publication journal.

Traceability: REQ-STATS-003, REQ-STATS-004, REQ-STATS-005, INV-STATS-002, INV-STATS-003.

Every test uses fake Telegram/Facebook/alert clients and a real
``digest-state.json`` under ``tmp_path``; no network and no real channel is
touched.  ``apply_digest`` is exercised directly (the orchestrator/window
tests live in ``tests/test_stats_digest_runner.py``).
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import pytest

from publisher.digest_state import (
    empty_digest_state,
    ensure_publication,
    load_digest_state,
    write_digest_state,
)
from publisher.errors import StateCorrupt
from publisher.facebook_client import FacebookApiError, FacebookUnknownOutcome
from publisher.stats_digest_apply import (
    ApplyOutcome,
    DigestMaterials,
    apply_digest,
    channel_view,
    needs_materials,
)
from publisher.telegram_client import TelegramApiError, TelegramUnknownOutcome

KIND = "weekly"
PERIOD = "2026-W51"
NOW_ISO = "2026-12-21T09:05:00+02:00"
RUN_ID = "test-run"
PNG = b"\x89PNG\r\n\x1a\n-fake-digest-card"

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #
class FakeTelegram:
    """Fake Telegram client; every non-send method fails the test if called."""

    def __init__(
        self,
        *,
        photo_ids: list[str] | None = None,
        photo_error: Exception | None = None,
        message_error: Exception | None = None,
    ) -> None:
        self._photo_ids = list(photo_ids or [])
        self.photo_error = photo_error
        self.message_error = message_error
        self.photos: list[tuple[bytes, str]] = []
        self.messages: list[str] = []

    def send_photo(self, photo_bytes: bytes, caption: str) -> str:
        if self.photo_error is not None:
            raise self.photo_error
        self.photos.append((photo_bytes, caption))
        if self._photo_ids:
            return self._photo_ids.pop(0)
        return f"tg-{len(self.photos)}"

    def send_message(self, text: str) -> str:
        if self.message_error is not None:
            raise self.message_error
        self.messages.append(text)
        return f"alert-{len(self.messages)}"

    def edit_message(self, remote_id: str, text: str) -> None:
        raise AssertionError("published digest posts must never be edited")

    def edit_caption(self, remote_id: str, caption: str) -> None:
        raise AssertionError("published digest posts must never be edited")

    def pin_message(self, remote_id: str) -> None:
        raise AssertionError("digest pipeline must not pin posts")

    def delete_message(self, remote_id: str) -> None:
        raise AssertionError("digest pipeline must not delete posts")


class FakeAlert:
    """Dedicated alert sink (admin chat), recording every sent message."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.messages: list[str] = []

    def send_message(self, text: str) -> str:
        if self.error is not None:
            raise self.error
        self.messages.append(text)
        return f"alert-{len(self.messages)}"


class FakeFacebook:
    """Fake Facebook page client; edit/delete fail the test if called."""

    def __init__(
        self,
        *,
        post_ids: list[str] | None = None,
        upload_error: Exception | None = None,
        post_error: Exception | None = None,
    ) -> None:
        self._post_ids = list(post_ids or [])
        self.upload_error = upload_error
        self.post_error = post_error
        self.uploads: list[bytes] = []
        self.posts: list[tuple[str, list[str]]] = []

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        if self.upload_error is not None:
            raise self.upload_error
        self.uploads.append(image_bytes)
        return f"photo-{len(self.uploads)}"

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        if self.post_error is not None:
            raise self.post_error
        self.posts.append((message, list(photo_ids)))
        if self._post_ids:
            return self._post_ids.pop(0)
        return f"fb-{len(self.posts)}"

    def edit_post(self, post_id: str, message: str) -> None:
        raise AssertionError("published digest posts must never be edited")

    def delete_post(self, post_id: str) -> None:
        raise AssertionError("digest pipeline must not delete posts")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _materials() -> DigestMaterials:
    return DigestMaterials(
        title="title",
        telegram_caption="telegram caption",
        facebook_text="facebook text",
        image_png=PNG,
    )


def _state_path(tmp_path: Path) -> Path:
    return tmp_path / "digest-state.json"


def _apply(
    tmp_path: Path,
    *,
    revision: int = 1,
    sha: str = SHA_A,
    materials: DigestMaterials | None = None,
    dry_run: bool = False,
    replace: bool = False,
    tg: FakeTelegram | None = None,
    fb: FakeFacebook | None = None,
    alert: FakeAlert | FakeTelegram | None = None,
) -> tuple[ApplyOutcome, Path]:
    path = _state_path(tmp_path)
    state = load_digest_state(path)
    if materials is None and not dry_run and not replace:
        materials = _materials()
    outcome = apply_digest(
        state=state,
        state_path=path,
        kind=KIND,
        period=PERIOD,
        revision=revision,
        source_sha256=sha,
        materials=materials,
        now_iso=NOW_ISO,
        run_id=RUN_ID,
        dry_run=dry_run,
        replace=replace,
        telegram_client=tg,
        facebook_client=fb,
        alert_client=alert,
    )
    return outcome, path


def _publish_initial(
    tmp_path: Path,
    *,
    tg_ids: list[str] | None = None,
    fb_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Publish revision 1/SHA_A to both channels and return the journal record."""
    tg = FakeTelegram(photo_ids=tg_ids or ["tg-1"])
    fb = FakeFacebook(post_ids=fb_ids or ["fb-1"])
    outcome, path = _apply(tmp_path, tg=tg, fb=fb, alert=FakeAlert())
    assert outcome.item_state == "published", outcome.reason
    record = load_digest_state(path)["publications"][0]
    assert isinstance(record, dict)
    return record


def _record(path: Path) -> dict[str, Any]:
    state = load_digest_state(path)
    publications = state["publications"]
    assert len(publications) == 1
    record: dict[str, Any] = publications[0]
    return record


# --------------------------------------------------------------------------- #
# Fresh publication and idempotency
# --------------------------------------------------------------------------- #
def test_apply_publishes_telegram_then_facebook_and_persists_ids(tmp_path: Path) -> None:
    tg = FakeTelegram(photo_ids=["tg-101"])
    fb = FakeFacebook(post_ids=["fb-202"])
    alert = FakeAlert()

    outcome, path = _apply(tmp_path, tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "published"
    assert outcome.published_any is True
    assert outcome.state_changed is True
    assert outcome.alerts == []
    assert outcome.channels["telegram"] == {
        "state": "published",
        "remote_id": "tg-101",
        "published_at": NOW_ISO,
    }
    assert outcome.channels["facebook"] == {
        "state": "published",
        "remote_id": "fb-202",
        "published_at": NOW_ISO,
    }
    # Telegram: send_photo(image_bytes, caption).
    assert tg.photos == [(PNG, "telegram caption")]
    # Facebook: upload unpublished photo, then create_post(message, [photo_id]).
    assert fb.uploads == [PNG]
    assert fb.posts == [("facebook text", ["photo-1"])]
    assert alert.messages == []

    state = load_digest_state(path)
    record = _record(path)
    assert record["status"] == "published"
    assert record["revision"] == 1
    assert record["source_sha256"] == SHA_A
    assert record["telegram"] == {"remote_id": "tg-101", "published_at": NOW_ISO}
    assert record["facebook"] == {"remote_id": "fb-202", "published_at": NOW_ISO}
    assert record["first_published_at"] == NOW_ISO
    assert record["post_publish_changes"] == []
    assert record["previous_remote_ids"] == []
    assert state["last_weekly"] == PERIOD
    assert state["last_monthly"] is None
    assert state["alerts_sent"] == []


def test_apply_rerun_is_idempotent_and_never_resends(tmp_path: Path) -> None:
    _publish_initial(tmp_path)
    path = _state_path(tmp_path)
    before = path.read_text(encoding="utf-8")

    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeAlert()
    outcome, path = _apply(tmp_path, materials=None, tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "already_published"
    assert outcome.state_changed is False
    assert outcome.alerts == []
    assert tg.photos == []
    assert fb.uploads == [] and fb.posts == []
    assert alert.messages == []
    assert path.read_text(encoding="utf-8") == before
    assert _record(path)["telegram"]["remote_id"] == "tg-1"
    assert _record(path)["facebook"]["remote_id"] == "fb-1"


def test_apply_dry_run_publishes_nothing_and_writes_no_state(tmp_path: Path) -> None:
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeAlert()

    outcome, path = _apply(tmp_path, dry_run=True, tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "dry_run"
    assert outcome.would_publish is True
    assert outcome.state_changed is False
    assert outcome.channels["telegram"]["state"] == "dry_run"
    assert outcome.channels["facebook"]["state"] == "dry_run"
    assert tg.photos == [] and tg.messages == []
    assert fb.uploads == [] and fb.posts == []
    assert alert.messages == []
    assert not path.exists()
    assert not (tmp_path / "stats-digest-report.json").exists()


def test_apply_without_any_channel_fails_closed(tmp_path: Path) -> None:
    outcome, path = _apply(tmp_path, tg=None, fb=None, alert=FakeAlert())

    assert outcome.item_state == "failed"
    assert outcome.error == "no_channels"
    assert outcome.published_any is False
    assert not path.exists()


def test_needs_materials_matches_publication_plan() -> None:
    blackhole: dict[str, Any] = {}
    configured = ("telegram", "facebook")
    assert needs_materials(
        None, revision=1, source_sha256=SHA_A, replace=False, configured=configured
    )
    record: dict[str, Any] = {
        "revision": 1,
        "source_sha256": SHA_A,
        "status": "partial",
        "telegram": None,
        "facebook": None,
    }
    # Changed source with a confirmed post: pure observation unless --replace.
    posted = {**record, "telegram": {"remote_id": "tg-1", "published_at": NOW_ISO}}
    assert not needs_materials(
        posted, revision=2, source_sha256=SHA_B, replace=False, configured=configured
    )
    assert needs_materials(
        posted, revision=2, source_sha256=SHA_B, replace=True, configured=configured
    )
    # Unposted record with a changed source adopts the fresh revision -> render.
    assert needs_materials(
        record, revision=2, source_sha256=SHA_B, replace=False, configured=configured
    )
    # Same source: only pending configured channels need materials.
    assert needs_materials(
        record, revision=1, source_sha256=SHA_A, replace=False, configured=configured
    )
    assert not needs_materials(
        posted, revision=1, source_sha256=SHA_A, replace=False, configured=("telegram",)
    )
    assert blackhole == {}


# --------------------------------------------------------------------------- #
# Partial channels, unknown outcomes and alert retries
# --------------------------------------------------------------------------- #
def test_partial_channel_failure_is_caught_up_next_run(tmp_path: Path) -> None:
    tg = FakeTelegram(photo_ids=["tg-1"])
    fb_fail = FakeFacebook(post_error=FacebookApiError(190, "invalid token", http_status=400))
    alert = FakeAlert()

    outcome, path = _apply(tmp_path, tg=tg, fb=fb_fail, alert=alert)

    assert outcome.item_state == "partial"
    assert outcome.published_any is True
    assert tg.photos == [(PNG, "telegram caption")]
    assert fb_fail.uploads == [PNG]
    assert fb_fail.posts == []
    assert len(alert.messages) == 1
    assert "facebook" in alert.messages[0]
    record = _record(path)
    assert record["status"] == "partial"
    assert record["telegram"]["remote_id"] == "tg-1"
    assert record["facebook"] is None
    assert record["first_published_at"] == NOW_ISO
    state = load_digest_state(path)
    assert state["last_weekly"] is None
    assert len(state["alerts_sent"]) == 1
    assert outcome.channels["facebook"]["state"] == "failed"
    assert outcome.channels["facebook"]["error"].startswith("FacebookApiError")

    # Next run: only the missing channel is published; Telegram is not repeated.
    tg2 = FakeTelegram()
    fb2 = FakeFacebook(post_ids=["fb-2"])
    alert2 = FakeAlert()
    outcome2, path = _apply(tmp_path, tg=tg2, fb=fb2, alert=alert2)

    assert outcome2.item_state == "published"
    assert tg2.photos == []
    assert fb2.uploads == [PNG]
    assert fb2.posts == [("facebook text", ["photo-1"])]
    assert alert2.messages == []
    record = _record(path)
    assert record["status"] == "published"
    assert record["telegram"]["remote_id"] == "tg-1"
    assert record["facebook"]["remote_id"] == "fb-2"
    assert load_digest_state(path)["last_weekly"] == PERIOD
    assert outcome2.channels["telegram"]["state"] == "already_published"

    # Third run is a pure no-op.
    tg3 = FakeTelegram()
    fb3 = FakeFacebook()
    outcome3, _path = _apply(tmp_path, materials=None, tg=tg3, fb=fb3, alert=FakeAlert())
    assert outcome3.item_state == "already_published"
    assert tg3.photos == [] and fb3.posts == []


def test_unknown_outcome_is_recorded_and_never_resent(tmp_path: Path) -> None:
    tg = FakeTelegram(photo_error=TelegramUnknownOutcome("timeout after sendPhoto"))
    fb = FakeFacebook(post_ids=["fb-1"])
    alert = FakeAlert()

    outcome, path = _apply(tmp_path, tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "unknown_outcome"
    assert tg.photos == []
    assert fb.posts == [("facebook text", ["photo-1"])]
    assert len(alert.messages) == 1
    assert "telegram" in alert.messages[0]
    record = _record(path)
    assert record["status"] == "unknown_outcome"
    assert record["telegram"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": NOW_ISO,
    }
    assert record["facebook"] == {"remote_id": "fb-1", "published_at": NOW_ISO}
    state = load_digest_state(path)
    assert state["last_weekly"] is None
    assert any("unknown-outcome" in key for key in state["alerts_sent"])

    # Next run: neither channel is resent and the alert is deduped.
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert2 = FakeAlert()
    outcome2, path = _apply(tmp_path, tg=tg2, fb=fb2, alert=alert2)

    assert outcome2.item_state == "unknown_outcome"
    assert tg2.photos == [] and fb2.posts == []
    assert alert2.messages == []
    assert outcome2.alerts[0]["status"] == "deduped"
    assert load_digest_state(path)["last_weekly"] is None


def test_unknown_facebook_outcome_alert_is_retried_when_not_delivered(tmp_path: Path) -> None:
    tg = FakeTelegram(photo_ids=["tg-1"])
    fb = FakeFacebook(post_error=FacebookUnknownOutcome("connection reset after feed post"))
    outcome, path = _apply(tmp_path, tg=tg, fb=fb, alert=None)

    assert outcome.item_state == "unknown_outcome"
    assert outcome.alerts == [
        {**outcome.alerts[0], "status": "not_configured", "category": "unknown_outcome"}
    ]
    record = _record(path)
    assert record["status"] == "unknown_outcome"
    assert record["telegram"]["remote_id"] == "tg-1"
    assert record["facebook"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": NOW_ISO,
    }
    assert load_digest_state(path)["alerts_sent"] == []

    # Alert client configured later: the alert is delivered, the post is not resent.
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert = FakeAlert()
    outcome2, path = _apply(tmp_path, tg=tg2, fb=fb2, alert=alert)
    assert outcome2.item_state == "unknown_outcome"
    assert tg2.photos == [] and fb2.posts == [] and fb2.uploads == []
    assert len(alert.messages) == 1
    assert outcome2.alerts[0]["status"] == "sent"
    assert "facebook" in alert.messages[0]
    assert len(load_digest_state(path)["alerts_sent"]) == 1

    # And then deduped.
    alert2 = FakeAlert()
    outcome3, _path = _apply(tmp_path, tg=FakeTelegram(), fb=FakeFacebook(), alert=alert2)
    assert outcome3.item_state == "unknown_outcome"
    assert outcome3.alerts[0]["status"] == "deduped"
    assert alert2.messages == []


def test_failed_alert_is_not_deduped_and_is_retried(tmp_path: Path) -> None:
    tg = FakeTelegram(photo_error=TelegramUnknownOutcome("timeout"))
    alert_fail = FakeAlert(error=TelegramApiError(500, "alert chat down"))
    outcome, path = _apply(tmp_path, tg=tg, fb=FakeFacebook(), alert=alert_fail)

    assert outcome.item_state == "unknown_outcome"
    assert outcome.alerts[0]["status"] == "failed"
    assert alert_fail.messages == []
    assert load_digest_state(path)["alerts_sent"] == []

    alert = FakeAlert()
    outcome2, path = _apply(tmp_path, tg=FakeTelegram(), fb=FakeFacebook(), alert=alert)
    assert outcome2.item_state == "unknown_outcome"
    assert outcome2.alerts[0]["status"] == "sent"
    assert len(alert.messages) == 1
    assert len(load_digest_state(path)["alerts_sent"]) == 1


def test_prepublish_revision_refresh_adopts_fresh_source(tmp_path: Path) -> None:
    path = _state_path(tmp_path)
    state = empty_digest_state()
    ensure_publication(
        state,
        kind=KIND,
        period=PERIOD,
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW_ISO,
    )
    write_digest_state(path, state)

    tg = FakeTelegram(photo_ids=["tg-fresh"])
    fb = FakeFacebook(post_ids=["fb-fresh"])
    alert = FakeAlert()
    outcome, path = _apply(tmp_path, revision=2, sha=SHA_B, tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "published"
    assert alert.messages == []
    record = _record(path)
    assert record["revision"] == 2
    assert record["source_sha256"] == SHA_B
    assert record["telegram"]["remote_id"] == "tg-fresh"
    assert record["facebook"]["remote_id"] == "fb-fresh"
    assert record["post_publish_changes"] == []
    assert record["previous_remote_ids"] == []


# --------------------------------------------------------------------------- #
# Post-publication source changes and --replace
# --------------------------------------------------------------------------- #
def test_post_publish_source_change_records_and_alerts_once_without_editing(tmp_path: Path) -> None:
    _publish_initial(tmp_path, tg_ids=["tg-1"], fb_ids=["fb-1"])
    path = _state_path(tmp_path)

    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeAlert()
    outcome, path = _apply(
        tmp_path, revision=2, sha=SHA_B, materials=None, tg=tg, fb=fb, alert=alert
    )

    assert outcome.item_state == "post_publish_change"
    assert outcome.published_any is False
    assert outcome.would_publish is False
    assert tg.photos == [] and tg.messages == []
    assert fb.uploads == [] and fb.posts == [] and fb.edit_post is not None
    assert len(alert.messages) == 1
    assert "rev 1 -> 2" in html.unescape(alert.messages[0])
    assert "&gt;" in alert.messages[0]  # dynamic detail is HTML-escaped for Telegram
    record = _record(path)
    # The published post is left exactly as it was: old revision, old ids.
    assert record["revision"] == 1
    assert record["source_sha256"] == SHA_A
    assert record["telegram"] == {"remote_id": "tg-1", "published_at": NOW_ISO}
    assert record["facebook"] == {"remote_id": "fb-1", "published_at": NOW_ISO}
    assert record["status"] == "published"
    assert record["post_publish_changes"] == [
        {
            "revision": 2,
            "source_sha256": SHA_B,
            "observed_at": NOW_ISO,
            "alerted": True,
        }
    ]
    state = load_digest_state(path)
    assert state["last_weekly"] == PERIOD
    assert len(state["alerts_sent"]) == 1
    assert any("post-publish-change" in key for key in state["alerts_sent"])

    # Same changed revision observed again: no second entry, no second alert.
    before = path.read_text(encoding="utf-8")
    alert2 = FakeAlert()
    outcome2, path = _apply(
        tmp_path,
        revision=2,
        sha=SHA_B,
        materials=None,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert2,
    )
    assert outcome2.item_state == "post_publish_change"
    assert outcome2.alerts[0]["status"] == "deduped"
    assert alert2.messages == []
    assert _record(path)["post_publish_changes"] == [
        {
            "revision": 2,
            "source_sha256": SHA_B,
            "observed_at": NOW_ISO,
            "alerted": True,
        }
    ]
    assert path.read_text(encoding="utf-8") == before

    # A further changed revision is a new condition: new entry + one new alert.
    alert3 = FakeAlert()
    outcome3, path = _apply(
        tmp_path,
        revision=3,
        sha=SHA_C,
        materials=None,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert3,
    )
    assert outcome3.item_state == "post_publish_change"
    assert outcome3.alerts[0]["status"] == "sent"
    assert len(alert3.messages) == 1
    changes = _record(path)["post_publish_changes"]
    assert [change["revision"] for change in changes] == [2, 3]
    assert [change["source_sha256"] for change in changes] == [SHA_B, SHA_C]
    assert all(change["alerted"] is True for change in changes)
    assert _record(path)["telegram"]["remote_id"] == "tg-1"


def test_replace_publishes_new_posts_and_preserves_previous_ids(tmp_path: Path) -> None:
    _publish_initial(tmp_path, tg_ids=["tg-old"], fb_ids=["fb-old"])
    path = _state_path(tmp_path)
    original = _record(path)

    tg = FakeTelegram(photo_ids=["tg-new"])
    fb = FakeFacebook(post_ids=["fb-new"])
    alert = FakeAlert()
    outcome, path = _apply(
        tmp_path,
        revision=2,
        sha=SHA_B,
        materials=_materials(),
        replace=True,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert outcome.item_state == "replaced"
    assert outcome.published_any is True
    assert tg.photos == [(PNG, "telegram caption")]
    assert fb.uploads == [PNG]
    assert fb.posts == [("facebook text", ["photo-1"])]
    assert alert.messages == []

    record = _record(path)
    assert record["revision"] == 2
    assert record["source_sha256"] == SHA_B
    assert record["status"] == "published"
    assert record["telegram"] == {"remote_id": "tg-new", "published_at": NOW_ISO}
    assert record["facebook"] == {"remote_id": "fb-new", "published_at": NOW_ISO}
    # Old ids are archived; the old posts themselves are never edited or deleted.
    assert record["previous_remote_ids"] == [
        {"revision": 1, "telegram": "tg-old", "facebook": "fb-old"}
    ]
    assert record["post_publish_changes"] == []
    assert record["first_published_at"] == original["first_published_at"]
    assert load_digest_state(path)["last_weekly"] == PERIOD

    # Re-running --replace on the unchanged source is a no-op.
    tg2 = FakeTelegram()
    fb2 = FakeFacebook()
    alert2 = FakeAlert()
    outcome2, _path = _apply(
        tmp_path,
        revision=2,
        sha=SHA_B,
        materials=None,
        replace=True,
        tg=tg2,
        fb=fb2,
        alert=alert2,
    )
    assert outcome2.item_state == "already_published"
    assert tg2.photos == [] and fb2.posts == []
    assert alert2.messages == []


def test_second_replace_archives_each_generation(tmp_path: Path) -> None:
    _publish_initial(tmp_path, tg_ids=["tg-1"], fb_ids=["fb-1"])
    outcome, path = _apply(
        tmp_path,
        revision=2,
        sha=SHA_B,
        materials=_materials(),
        replace=True,
        tg=FakeTelegram(photo_ids=["tg-2"]),
        fb=FakeFacebook(post_ids=["fb-2"]),
        alert=FakeAlert(),
    )
    assert outcome.item_state == "replaced"

    outcome2, path = _apply(
        tmp_path,
        revision=3,
        sha=SHA_C,
        materials=_materials(),
        replace=True,
        tg=FakeTelegram(photo_ids=["tg-3"]),
        fb=FakeFacebook(post_ids=["fb-3"]),
        alert=FakeAlert(),
    )
    assert outcome2.item_state == "replaced"
    record = _record(path)
    assert record["revision"] == 3
    assert record["previous_remote_ids"] == [
        {"revision": 1, "telegram": "tg-1", "facebook": "fb-1"},
        {"revision": 2, "telegram": "tg-2", "facebook": "fb-2"},
    ]
    assert record["telegram"]["remote_id"] == "tg-3"
    assert record["facebook"]["remote_id"] == "fb-3"


def test_replace_dry_run_does_not_mutate_state_or_send(tmp_path: Path) -> None:
    _publish_initial(tmp_path)
    path = _state_path(tmp_path)
    before = path.read_text(encoding="utf-8")
    tg = FakeTelegram()
    fb = FakeFacebook()
    alert = FakeAlert()

    outcome, path = _apply(
        tmp_path,
        revision=2,
        sha=SHA_B,
        materials=_materials(),
        replace=True,
        dry_run=True,
        tg=tg,
        fb=fb,
        alert=alert,
    )

    assert outcome.item_state == "dry_run"
    assert outcome.would_publish is True
    assert outcome.state_changed is False
    assert "replace" in (outcome.reason or "")
    assert tg.photos == [] and fb.posts == []
    assert alert.messages == []
    assert path.read_text(encoding="utf-8") == before
    assert _record(path)["revision"] == 1
    assert _record(path)["previous_remote_ids"] == []


def test_post_publish_change_dry_run_reports_without_writing_or_alerting(tmp_path: Path) -> None:
    _publish_initial(tmp_path)
    path = _state_path(tmp_path)
    before = path.read_text(encoding="utf-8")
    alert = FakeAlert()

    outcome, path = _apply(
        tmp_path,
        revision=2,
        sha=SHA_B,
        materials=None,
        dry_run=True,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=alert,
    )

    assert outcome.item_state == "post_publish_change"
    assert outcome.alerts[0]["status"] == "would_send"
    assert outcome.post_publish_change is not None
    assert outcome.post_publish_change["revision"] == 2
    assert outcome.post_publish_change["alerted"] is False
    assert alert.messages == []
    assert path.read_text(encoding="utf-8") == before
    assert _record(path)["post_publish_changes"] == []


def test_corrupt_state_is_never_overwritten_by_apply(tmp_path: Path) -> None:
    path = _state_path(tmp_path)
    path.write_text("not a journal", encoding="utf-8")
    with pytest.raises(StateCorrupt):
        load_digest_state(path)
    assert path.read_text(encoding="utf-8") == "not a journal"


# --------------------------------------------------------------------------- #
# 4-post Telegram weekly series (Variant C2): order, notifications, stop-on-error
# --------------------------------------------------------------------------- #
class SeriesFakeTelegram:
    """Tracks ``disable_notification`` and supports per-call failures."""

    def __init__(
        self,
        *,
        photo_ids: list[str] | None = None,
        text_ids: list[str] | None = None,
        fail_on_call: int | None = None,
        fail_on_text_call: int | None = None,
        fail_error: Exception | None = None,
    ) -> None:
        self._photo_ids = list(photo_ids or [])
        self._text_ids = list(text_ids or [])
        self.fail_on_call = fail_on_call
        self.fail_on_text_call = fail_on_text_call
        self.fail_error = fail_error
        self.calls: list[tuple[bytes, str, bool]] = []
        self.text_calls: list[tuple[str, bool]] = []
        self.messages: list[str] = []
        self.events: list[tuple[str, str, bool]] = []

    def send_photo(
        self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
    ) -> str:
        call_num = len(self.calls) + 1
        if self.fail_on_call == call_num and self.fail_error is not None:
            self.fail_on_call = None
            raise self.fail_error
        self.calls.append((photo_bytes, caption, disable_notification))
        self.events.append(("photo", caption, disable_notification))
        if self._photo_ids:
            return self._photo_ids.pop(0)
        return f"tg-s-{call_num}"

    def send_message(self, text: str, *, disable_notification: bool = False) -> str:
        call_num = len(self.text_calls) + 1
        if self.fail_on_text_call == call_num and self.fail_error is not None:
            self.fail_on_text_call = None
            raise self.fail_error
        self.text_calls.append((text, disable_notification))
        self.messages.append(text)
        self.events.append(("text", text, disable_notification))
        if self._text_ids:
            return self._text_ids.pop(0)
        return f"tg-t-{call_num}"

    def edit_message(self, remote_id: str, text: str) -> None:
        raise AssertionError("never edit")

    def edit_caption(self, remote_id: str, caption: str) -> None:
        raise AssertionError("never edit")

    def pin_message(self, remote_id: str) -> None:
        raise AssertionError("never pin")

    def delete_message(self, remote_id: str) -> None:
        raise AssertionError("never delete")


def _series_materials() -> DigestMaterials:
    from publisher.stats_digest_apply import TelegramPostMaterial

    slots = ("summary", "gpv", "outages", "okrugs")
    return DigestMaterials(
        title="title",
        telegram_caption="legacy caption",
        facebook_text="facebook text",
        image_png=PNG,
        telegram_series=tuple(
            TelegramPostMaterial(
                slot=slot,
                image_png=PNG + slot.encode(),
                caption=f"caption {slot}",
                disable_notification=(idx > 0),
            )
            for idx, slot in enumerate(slots)
        ),
    )


def test_series_publishes_4_posts_with_silent_posts_2_to_4_and_replaces_all_ids(
    tmp_path: Path,
) -> None:
    tg = SeriesFakeTelegram(photo_ids=["101", "102", "103", "104"])
    fb = FakeFacebook(post_ids=["fb-1"])
    alert = FakeAlert()

    outcome, path = _apply(tmp_path, materials=_series_materials(), tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "published"
    assert [c[1] for c in tg.calls] == [
        "caption summary",
        "caption gpv",
        "caption outages",
        "caption okrugs",
    ]
    assert [c[2] for c in tg.calls] == [False, True, True, True]
    assert fb.posts == [("facebook text", ["photo-1"])]
    assert alert.messages == []

    record = _record(path)
    assert record["status"] == "published"
    assert record["telegram"]["status"] == "published"
    assert record["telegram"]["remote_id"] == "101"
    assert {k: v["remote_id"] for k, v in record["telegram"]["posts"].items()} == {
        "summary": "101",
        "gpv": "102",
        "outages": "103",
        "okrugs": "104",
    }

    # Explicit --replace archives all 4 Telegram IDs.
    tg2 = SeriesFakeTelegram(photo_ids=["201", "202", "203", "204"])
    fb2 = FakeFacebook(post_ids=["fb-2"])
    outcome2, path = _apply(
        tmp_path,
        revision=2,
        sha=SHA_B,
        materials=_series_materials(),
        replace=True,
        tg=tg2,
        fb=fb2,
        alert=FakeAlert(),
    )
    assert outcome2.item_state == "replaced"
    record2 = _record(path)
    assert record2["previous_remote_ids"] == [
        {
            "revision": 1,
            "telegram": {
                "summary": "101",
                "gpv": "102",
                "outages": "103",
                "okrugs": "104",
            },
            "facebook": "fb-1",
        }
    ]
    assert {k: v["remote_id"] for k, v in record2["telegram"]["posts"].items()} == {
        "summary": "201",
        "gpv": "202",
        "outages": "203",
        "okrugs": "204",
    }


def test_series_stops_immediately_on_failed_slot_and_catches_up_in_order(
    tmp_path: Path,
) -> None:
    tg = SeriesFakeTelegram(
        photo_ids=["101"],
        fail_on_call=2,
        fail_error=TelegramApiError(500, "boom on gpv"),
    )
    fb = FakeFacebook(post_ids=["fb-1"])
    alert = FakeAlert()

    outcome, path = _apply(tmp_path, materials=_series_materials(), tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "partial"
    # Slot 1 sent, slot 2 failed -> slots 3 and 4 MUST NOT be sent out of order!
    assert [c[1] for c in tg.calls] == ["caption summary"]
    assert len(alert.messages) == 1
    assert "telegram:gpv" in alert.messages[0]
    record = _record(path)
    assert record["telegram"]["status"] == "partial"
    assert record["telegram"]["posts"]["summary"]["remote_id"] == "101"
    assert record["telegram"]["posts"]["gpv"] is None
    assert record["telegram"]["posts"]["outages"] is None
    assert record["telegram"]["posts"]["okrugs"] is None
    assert record["facebook"]["remote_id"] == "fb-1"

    # Next run resumes strictly from slot 2 -> 3 -> 4; slot 1 and FB are NOT resent.
    tg2 = SeriesFakeTelegram(photo_ids=["102", "103", "104"])
    fb2 = FakeFacebook()
    alert2 = FakeAlert()
    outcome2, path = _apply(tmp_path, materials=_series_materials(), tg=tg2, fb=fb2, alert=alert2)

    assert outcome2.item_state == "published"
    assert [c[1] for c in tg2.calls] == ["caption gpv", "caption outages", "caption okrugs"]
    assert [c[2] for c in tg2.calls] == [True, True, True]
    assert fb2.posts == []
    assert alert2.messages == []
    assert _record(path)["status"] == "published"


def test_series_stops_on_unknown_outcome_and_never_resends(tmp_path: Path) -> None:
    tg = SeriesFakeTelegram(
        photo_ids=["101"],
        fail_on_call=2,
        fail_error=TelegramUnknownOutcome("timeout on gpv"),
    )
    alert = FakeAlert()

    outcome, path = _apply(tmp_path, materials=_series_materials(), tg=tg, fb=None, alert=alert)

    assert outcome.item_state == "unknown_outcome"
    assert [c[1] for c in tg.calls] == ["caption summary"]
    assert len(alert.messages) == 1
    assert "telegram:gpv" in alert.messages[0]
    record = _record(path)
    assert record["telegram"]["status"] == "unknown_outcome"
    assert record["telegram"]["posts"]["gpv"]["status"] == "unknown_outcome"
    assert record["telegram"]["posts"]["outages"] is None
    assert record["telegram"]["posts"]["okrugs"] is None

    # Next run must NOT resend slot 2 or jump to slots 3/4.
    tg2 = SeriesFakeTelegram()
    alert2 = FakeAlert()
    outcome2, _path = _apply(tmp_path, materials=_series_materials(), tg=tg2, fb=None, alert=alert2)
    assert outcome2.item_state == "unknown_outcome"
    assert tg2.calls == []
    assert alert2.messages == []


def test_facebook_carousel_uploads_4_photos_and_creates_single_post(tmp_path: Path) -> None:
    fb_imgs = (b"png-1", b"png-2", b"png-3", b"png-4")
    mat = DigestMaterials(
        title="title",
        telegram_caption="tg",
        facebook_text="fb carousel text",
        image_png=PNG,
        facebook_images=fb_imgs,
    )
    fb = FakeFacebook(post_ids=["fb-carousel-1"])
    outcome, path = _apply(tmp_path, materials=mat, tg=None, fb=fb, alert=FakeAlert())

    assert outcome.item_state == "published"
    assert fb.uploads == list(fb_imgs)
    assert fb.posts == [("fb carousel text", ["photo-1", "photo-2", "photo-3", "photo-4"])]
    assert _record(path)["facebook"]["remote_id"] == "fb-carousel-1"


def test_facebook_carousel_upload_failure_and_unknown_outcome(tmp_path: Path) -> None:
    fb_imgs = (b"png-1", b"png-2", b"png-3", b"png-4")
    mat = DigestMaterials(
        title="title",
        telegram_caption="tg",
        facebook_text="fb carousel text",
        image_png=PNG,
        facebook_images=fb_imgs,
    )

    class FailOnThirdFacebook(FakeFacebook):
        def __init__(self, error: Exception) -> None:
            super().__init__()
            self._error = error

        def upload_unpublished_photo(self, image_bytes: bytes) -> str:
            if len(self.uploads) == 2:
                raise self._error
            return super().upload_unpublished_photo(image_bytes)

    fb_fail = FailOnThirdFacebook(
        FacebookApiError(1, "upload boom", http_status=503, is_transient=True)
    )
    outcome, _path = _apply(
        tmp_path / "fail", materials=mat, tg=None, fb=fb_fail, alert=FakeAlert()
    )
    assert outcome.item_state == "partial"
    assert outcome.channels["facebook"]["state"] == "failed"
    assert fb_fail.posts == []

    fb_unk_upload = FailOnThirdFacebook(
        FacebookApiError(1, "upload timeout", http_status=503, is_transient=True)
    )
    outcome_up, path_up = _apply(
        tmp_path / "unk_upload", materials=mat, tg=None, fb=fb_unk_upload, alert=FakeAlert()
    )
    # Timeout during unpublished photo upload NEVER creates a feed post -> retryable failed.
    assert outcome_up.item_state == "partial"
    assert outcome_up.channels["facebook"]["state"] == "failed"
    assert fb_unk_upload.posts == []
    assert _record(path_up)["facebook"] is None

    class FailCreateFacebook(FakeFacebook):
        def create_post(self, message: str, photo_ids: list[str]) -> str:
            raise FacebookUnknownOutcome("create_post timeout")

    fb_unk_post = FailCreateFacebook()
    outcome_unk, path_unk = _apply(
        tmp_path / "unk_post", materials=mat, tg=None, fb=fb_unk_post, alert=FakeAlert()
    )
    assert outcome_unk.item_state == "unknown_outcome"
    assert outcome_unk.channels["facebook"]["state"] == "unknown_outcome"
    assert len(fb_unk_post.uploads) == 4
    assert _record(path_unk)["facebook"]["status"] == "unknown_outcome"


def _series_materials_with_followup() -> DigestMaterials:
    from publisher.stats_digest_apply import TelegramPostMaterial

    slots = ("summary", "gpv", "outages", "okrugs")
    return DigestMaterials(
        title="title",
        telegram_caption="legacy caption",
        facebook_text="facebook text",
        image_png=PNG,
        telegram_series=tuple(
            TelegramPostMaterial(
                slot=slot,
                image_png=PNG + slot.encode(),
                caption=f"caption {slot}",
                disable_notification=(idx > 0),
                followup_text=("gpv detail followup" if slot == "gpv" else None),
            )
            for idx, slot in enumerate(slots)
        ),
    )


def test_series_with_gpv_followup_order_catchup_unknown_and_replace(tmp_path: Path) -> None:
    mat = _series_materials_with_followup()
    # First run fails on gpv_followup text post -> stops before outages/okrugs.
    tg_fail = SeriesFakeTelegram(
        photo_ids=["101", "102"],
        fail_on_text_call=1,
        fail_error=TelegramApiError(500, "followup boom"),
    )
    alert1 = FakeAlert()
    out1, path = _apply(tmp_path / "ok", materials=mat, tg=tg_fail, fb=None, alert=alert1)
    assert out1.item_state == "partial"
    assert [(kind, txt) for kind, txt, _s in tg_fail.events] == [
        ("photo", "caption summary"),
        ("photo", "caption gpv"),
    ]
    assert "telegram:gpv_followup" in alert1.messages[0]
    rec1 = _record(path)
    assert rec1["telegram"]["posts"]["gpv"]["remote_id"] == "102"
    assert rec1["telegram"]["posts"]["gpv_followup"] is None
    assert rec1["telegram"]["posts"]["outages"] is None

    # Second run resumes strictly from gpv_followup (silent) -> outages -> okrugs.
    tg2 = SeriesFakeTelegram(photo_ids=["103", "104"], text_ids=["102b"])
    out2, path = _apply(tmp_path / "ok", materials=mat, tg=tg2, fb=None, alert=FakeAlert())
    assert out2.item_state == "published"
    assert tg2.events == [
        ("text", "gpv detail followup", True),
        ("photo", "caption outages", True),
        ("photo", "caption okrugs", True),
    ]
    rec2 = _record(path)
    assert rec2["telegram"]["posts"]["gpv_followup"]["remote_id"] == "102b"

    # Explicit --replace archives gpv_followup ID too.
    tg3 = SeriesFakeTelegram(photo_ids=["201", "202", "203", "204"], text_ids=["202b"])
    out3, path = _apply(
        tmp_path / "ok",
        revision=2,
        sha=SHA_B,
        materials=mat,
        replace=True,
        tg=tg3,
        fb=None,
        alert=FakeAlert(),
    )
    assert out3.item_state == "replaced"
    assert _record(path)["previous_remote_ids"][0]["telegram"] == {
        "summary": "101",
        "gpv": "102",
        "gpv_followup": "102b",
        "outages": "103",
        "okrugs": "104",
    }

    # Unknown outcome on gpv_followup halts the series and never resends.
    tg_unk = SeriesFakeTelegram(
        photo_ids=["301", "302"],
        fail_on_text_call=1,
        fail_error=TelegramUnknownOutcome("timeout on followup"),
    )
    alert_unk = FakeAlert()
    out_unk, path_unk = _apply(
        tmp_path / "unk_fu", materials=mat, tg=tg_unk, fb=None, alert=alert_unk
    )
    assert out_unk.item_state == "unknown_outcome"
    assert "telegram:gpv_followup" in alert_unk.messages[0]
    assert _record(path_unk)["telegram"]["posts"]["gpv_followup"]["status"] == "unknown_outcome"
    assert _record(path_unk)["telegram"]["posts"]["outages"] is None


# --------------------------------------------------------------------------- #
# p.2 — weekly Telegram series status is derived from its slots
# --------------------------------------------------------------------------- #
def _confirmed_slot(remote_id: str, published_at: str) -> dict[str, str]:
    return {"remote_id": remote_id, "published_at": published_at}


def _seed_series_record(
    tmp_path: Path,
    *,
    telegram_status: str,
    posts: dict[str, Any],
    remote_id: str | None = None,
    published_at: str | None = None,
    unknown_at: str | None = None,
    record_status: str = "unknown_outcome",
    last_weekly: str | None = None,
    with_facebook: bool = False,
    first_published_at: str | None = None,
) -> Path:
    """Write a deliberately stale manual-edit journal for reconciliation tests."""
    path = tmp_path / "digest-state.json"
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind=KIND,
        period=PERIOD,
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW_ISO,
    )
    record.update(
        {
            "status": record_status,
            "telegram": {
                "status": telegram_status,
                "remote_id": remote_id,
                "published_at": published_at,
                "unknown_at": unknown_at,
                "posts": posts,
            },
            "facebook": (
                _confirmed_slot("fb-w51", "2026-12-25T19:30:00+02:00") if with_facebook else None
            ),
            "first_published_at": first_published_at,
        }
    )
    state["last_weekly"] = last_weekly
    write_digest_state(path, state)
    return path


def test_stale_unknown_series_with_confirmed_slots_reports_live_and_normalizes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    posts = {
        "summary": _confirmed_slot("101", "2026-12-25T19:30:00+02:00"),
        "gpv": _confirmed_slot("102", "2026-12-25T19:31:00+02:00"),
        "outages": _confirmed_slot("103", "2026-12-25T19:32:00+02:00"),
        "okrugs": _confirmed_slot("104", "2026-12-25T19:33:00+02:00"),
    }
    path = _seed_series_record(
        tmp_path,
        telegram_status="unknown_outcome",
        posts=posts,
        remote_id="stale-999",
        published_at=None,
        unknown_at="2026-12-25T19:20:00+02:00",
        record_status="unknown_outcome",
        last_weekly=None,
        first_published_at="2026-12-25T19:30:00+02:00",
    )
    before = path.read_bytes()
    state = load_digest_state(path)
    stale_record = state["publications"][0]
    assert not needs_materials(
        stale_record,
        revision=1,
        source_sha256=SHA_A,
        replace=False,
        configured=("telegram",),
    )

    # Dry-run derives already_published from the slots and writes nothing.
    tg_dry = FakeTelegram()
    alert_dry = FakeAlert()
    dry_outcome, _ = _apply(
        tmp_path,
        dry_run=True,
        materials=None,
        tg=tg_dry,
        fb=None,
        alert=alert_dry,
    )
    assert dry_outcome.item_state == "already_published"
    assert dry_outcome.would_publish is False
    assert dry_outcome.state_changed is False
    assert dry_outcome.alerts == []
    tg_view = dry_outcome.channels["telegram"]
    assert tg_view["state"] == "already_published"
    assert tg_view["remote_id"] == "101"
    assert tg_view["published_at"] == posts["okrugs"]["published_at"]
    assert set(tg_view["posts"]) == {"summary", "gpv", "outages", "okrugs"}
    assert all(slot["state"] == "already_published" for slot in tg_view["posts"].values())
    assert tg_dry.photos == [] and tg_dry.messages == []
    assert alert_dry.messages == []
    assert path.read_bytes() == before
    assert load_digest_state(path)["last_weekly"] is None

    # Live-run: no channel calls, exactly one corrected journal write, last moves.
    writes: list[Path] = []
    real_write = write_digest_state

    def counting_write(target: Path, payload: dict[str, Any]) -> None:
        writes.append(target)
        real_write(target, payload)

    monkeypatch.setattr("publisher.stats_digest_apply.write_digest_state", counting_write)
    tg_live = FakeTelegram()
    alert_live = FakeAlert()
    live_outcome, _ = _apply(
        tmp_path,
        materials=None,
        tg=tg_live,
        fb=None,
        alert=alert_live,
    )

    assert live_outcome.item_state == "already_published"
    assert live_outcome.state_changed is True
    assert live_outcome.alerts == []
    assert tg_live.photos == [] and tg_live.messages == []
    assert alert_live.messages == []
    assert len(writes) == 1
    state = load_digest_state(path)
    assert state["last_weekly"] == PERIOD
    record = state["publications"][0]
    assert record["status"] == "published"
    assert record["telegram"]["status"] == "published"
    assert record["telegram"]["remote_id"] == "101"
    assert record["telegram"]["published_at"] == posts["okrugs"]["published_at"]
    assert record["telegram"]["unknown_at"] is None
    assert set(record["telegram"]["posts"]) == {"summary", "gpv", "outages", "okrugs"}
    assert record["telegram"]["posts"]["summary"]["remote_id"] == "101"

    # A subsequent run is a pure no-op (no write, no channel call).
    writes.clear()
    again_outcome, _ = _apply(
        tmp_path,
        materials=None,
        tg=FakeTelegram(),
        fb=None,
        alert=FakeAlert(),
    )
    assert again_outcome.item_state == "already_published"
    assert again_outcome.state_changed is False
    assert writes == []


def test_operator_null_gpv_retries_only_that_slot_and_does_not_resend_summary(
    tmp_path: Path,
) -> None:
    posts = {
        "summary": _confirmed_slot("101", "2026-12-25T19:30:00+02:00"),
        "gpv": None,
        "outages": _confirmed_slot("103", "2026-12-25T19:32:00+02:00"),
        "okrugs": _confirmed_slot("104", "2026-12-25T19:33:00+02:00"),
    }
    path = _seed_series_record(
        tmp_path,
        telegram_status="unknown_outcome",
        posts=posts,
        remote_id="stale-999",
        published_at=None,
        unknown_at="2026-12-25T19:20:00+02:00",
        record_status="unknown_outcome",
        last_weekly=None,
        first_published_at="2026-12-25T19:30:00+02:00",
    )
    before = path.read_bytes()
    record = load_digest_state(path)["publications"][0]
    assert needs_materials(
        record,
        revision=1,
        source_sha256=SHA_A,
        replace=False,
        configured=("telegram",),
    )
    # The stored summary is ignored: one null slot makes the channel partial.
    view = channel_view(record, configured=("telegram",), dry_run=False)
    assert view["telegram"]["state"] == "partial"
    assert view["telegram"]["posts"]["summary"]["state"] == "already_published"
    assert view["telegram"]["posts"]["gpv"]["state"] == "pending"
    assert view["telegram"]["remote_id"] == "101"

    dry_outcome, _ = _apply(
        tmp_path,
        dry_run=True,
        materials=None,
        tg=SeriesFakeTelegram(),
        fb=None,
        alert=FakeAlert(),
    )
    assert dry_outcome.item_state == "dry_run"
    assert dry_outcome.would_publish is True
    assert dry_outcome.channels["telegram"]["posts"]["summary"]["state"] == "already_published"
    assert dry_outcome.channels["telegram"]["posts"]["gpv"]["state"] == "dry_run"
    assert path.read_bytes() == before

    tg = SeriesFakeTelegram(photo_ids=["102-new"])
    alert = FakeAlert()
    outcome, _ = _apply(
        tmp_path,
        materials=_series_materials(),
        tg=tg,
        fb=None,
        alert=alert,
    )

    assert outcome.item_state == "published"
    # Only the reset gpv slot is published; summary/outages/okrugs are confirmed.
    assert tg.events == [("photo", "caption gpv", True)]
    assert alert.messages == []
    state = load_digest_state(path)
    assert state["last_weekly"] == PERIOD
    record = state["publications"][0]
    assert record["status"] == "published"
    assert record["telegram"]["status"] == "published"
    assert record["telegram"]["remote_id"] == "101"
    assert record["telegram"]["unknown_at"] is None
    assert record["telegram"]["posts"]["summary"]["remote_id"] == "101"
    assert record["telegram"]["posts"]["gpv"]["remote_id"] == "102-new"
    assert record["telegram"]["posts"]["outages"]["remote_id"] == "103"
    assert record["telegram"]["posts"]["okrugs"]["remote_id"] == "104"


def test_partial_series_with_unknown_gpv_followup_is_unknown_outcome_from_slot(
    tmp_path: Path,
) -> None:
    posts = {
        "summary": _confirmed_slot("101", "2026-12-25T19:30:00+02:00"),
        "gpv": _confirmed_slot("102", "2026-12-25T19:31:00+02:00"),
        "gpv_followup": {
            "remote_id": None,
            "status": "unknown_outcome",
            "unknown_at": "2026-12-25T19:34:00+02:00",
        },
        "outages": _confirmed_slot("103", "2026-12-25T19:32:00+02:00"),
        "okrugs": _confirmed_slot("104", "2026-12-25T19:33:00+02:00"),
    }
    path = _seed_series_record(
        tmp_path,
        telegram_status="partial",
        posts=posts,
        remote_id="101",
        published_at=None,
        unknown_at=None,
        record_status="partial",
        last_weekly=None,
        first_published_at="2026-12-25T19:30:00+02:00",
    )
    tg = FakeTelegram()
    alert = FakeAlert()
    outcome, _ = _apply(
        tmp_path,
        materials=_series_materials_with_followup(),
        tg=tg,
        fb=None,
        alert=alert,
    )

    assert outcome.item_state == "unknown_outcome"
    assert outcome.channels["telegram"]["state"] == "unknown_outcome"
    assert outcome.channels["telegram"]["posts"]["gpv_followup"]["state"] == "unknown_outcome"
    assert outcome.channels["telegram"]["unknown_at"] == "2026-12-25T19:34:00+02:00"
    assert tg.photos == [] and tg.messages == []
    assert len(alert.messages) == 1
    assert "telegram:gpv_followup" in alert.messages[0]
    assert "telegram:summary" not in alert.messages[0]
    state = load_digest_state(path)
    assert state["last_weekly"] is None
    record = state["publications"][0]
    assert record["status"] == "unknown_outcome"
    assert record["telegram"]["status"] == "unknown_outcome"
    assert record["telegram"]["unknown_at"] == "2026-12-25T19:34:00+02:00"
    assert record["telegram"]["published_at"] is None
    assert record["telegram"]["posts"]["gpv_followup"]["status"] == "unknown_outcome"
    assert record["telegram"]["posts"]["summary"]["remote_id"] == "101"

    # Operator confirms the followup slot only; the next run normalizes both
    # stored statuses and advances last_weekly without any channel call.
    record["telegram"]["posts"]["gpv_followup"] = _confirmed_slot(
        "102b", "2026-12-25T19:36:00+02:00"
    )
    # Leave the stored summaries deliberately stale (partial) to prove that only
    # the slot edit is required.
    write_digest_state(path, state)
    tg2 = FakeTelegram()
    alert2 = FakeAlert()
    outcome2, _ = _apply(
        tmp_path,
        materials=None,
        tg=tg2,
        fb=None,
        alert=alert2,
    )
    assert outcome2.item_state == "already_published"
    assert outcome2.state_changed is True
    assert tg2.photos == [] and tg2.messages == []
    assert alert2.messages == []
    normalized = load_digest_state(path)
    assert normalized["last_weekly"] == PERIOD
    record2 = normalized["publications"][0]
    assert record2["status"] == "published"
    assert record2["telegram"]["status"] == "published"
    assert record2["telegram"]["remote_id"] == "101"
    assert record2["telegram"]["published_at"] == "2026-12-25T19:36:00+02:00"
    assert record2["telegram"]["unknown_at"] is None


def test_legacy_w51_single_post_is_not_converted_or_rewritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "digest-state.json"
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind=KIND,
        period="2026-W51",
        revision=1,
        source_sha256=SHA_A,
        now_iso=NOW_ISO,
    )
    telegram_single = {
        "remote_id": "2086",
        "published_at": "2026-12-23T09:00:00+02:00",
    }
    facebook_single = {
        "remote_id": "1358327224024741_122135737851479201",
        "published_at": "2026-12-23T09:01:00+02:00",
    }
    record.update(
        {
            "status": "published",
            "telegram": telegram_single,
            "facebook": facebook_single,
            "first_published_at": "2026-12-23T09:00:00+02:00",
        }
    )
    state["last_weekly"] = "2026-W51"
    write_digest_state(path, state)
    before = path.read_bytes()

    dry_outcome, _ = _apply(
        tmp_path,
        dry_run=True,
        materials=None,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeAlert(),
    )
    assert dry_outcome.item_state == "already_published"
    assert dry_outcome.channels["telegram"] == {
        "state": "already_published",
        "remote_id": "2086",
        "published_at": "2026-12-23T09:00:00+02:00",
    }
    assert dry_outcome.channels["facebook"]["state"] == "already_published"
    assert path.read_bytes() == before

    writes: list[Path] = []
    real_write = write_digest_state

    def counting_write(target: Path, payload: dict[str, Any]) -> None:
        writes.append(target)
        real_write(target, payload)

    monkeypatch.setattr("publisher.stats_digest_apply.write_digest_state", counting_write)
    outcome, _ = _apply(
        tmp_path,
        materials=None,
        tg=FakeTelegram(),
        fb=FakeFacebook(),
        alert=FakeAlert(),
    )
    assert outcome.item_state == "already_published"
    assert outcome.state_changed is False
    assert writes == []
    assert path.read_bytes() == before
    loaded = load_digest_state(path)["publications"][0]
    assert loaded["telegram"] == telegram_single
    assert loaded["facebook"] == facebook_single
    assert "posts" not in loaded["telegram"]
    assert load_digest_state(path)["last_weekly"] == "2026-W51"


# --------------------------------------------------------------------------- #
# p.3 — ambiguous Facebook create_post errors become unknown_outcome
# --------------------------------------------------------------------------- #
class _AmbiguousCreateFacebook(FakeFacebook):
    """Raises a non-definitive create_post failure and counts attempts."""

    def __init__(self) -> None:
        super().__init__()
        self.create_attempts = 0

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        self.create_attempts += 1
        raise FacebookUnknownOutcome("create outcome unknown: facebook graph 500: server error")


def test_ambiguous_facebook_create_post_is_unknown_outcome_and_not_retried(
    tmp_path: Path,
) -> None:
    fb = _AmbiguousCreateFacebook()
    alert = FakeAlert()
    outcome, path = _apply(tmp_path, tg=None, fb=fb, alert=alert)

    assert outcome.item_state == "unknown_outcome"
    assert outcome.published_any is False
    assert outcome.channels["facebook"]["state"] == "unknown_outcome"
    assert outcome.channels["facebook"]["remote_id"] is None
    assert fb.uploads == [PNG]
    assert fb.create_attempts == 1
    assert len(outcome.alerts) == 1
    assert outcome.alerts[0]["category"] == "unknown_outcome"
    assert "unknown-outcome" in outcome.alerts[0]["key"]
    assert len(alert.messages) == 1
    assert "facebook" in alert.messages[0]

    state = load_digest_state(path)
    assert state["last_weekly"] is None
    record = state["publications"][0]
    assert record["status"] == "unknown_outcome"
    assert record["facebook"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": NOW_ISO,
    }
    assert record["telegram"] is None
    assert any("unknown-outcome" in key for key in state["alerts_sent"])

    # Next run: no upload and no create_post for the ambiguous target; alert deduped.
    fb2 = FakeFacebook()
    alert2 = FakeAlert()
    outcome2, path2 = _apply(tmp_path, tg=None, fb=fb2, alert=alert2)
    assert outcome2.item_state == "unknown_outcome"
    assert fb2.uploads == []
    assert fb2.posts == []
    assert alert2.messages == []
    assert outcome2.alerts[0]["status"] == "deduped"
    assert load_digest_state(path2)["publications"][0]["facebook"]["status"] == "unknown_outcome"


def test_definitive_facebook_create_error_is_failed_and_retried(tmp_path: Path) -> None:
    fb_fail = FakeFacebook(
        post_error=FacebookApiError(190, "invalid OAuth access token", http_status=400)
    )
    alert = FakeAlert()
    outcome, path = _apply(tmp_path, tg=None, fb=fb_fail, alert=alert)

    assert outcome.item_state == "partial"
    assert outcome.channels["facebook"]["state"] == "failed"
    assert outcome.channels["facebook"]["error"].startswith("FacebookApiError")
    assert fb_fail.uploads == [PNG]
    assert fb_fail.posts == []
    assert len(outcome.alerts) == 1
    assert outcome.alerts[0]["category"] == "channel_failed"
    assert len(alert.messages) == 1
    state = load_digest_state(path)
    assert state["last_weekly"] is None
    record = state["publications"][0]
    assert record["status"] == "partial"
    assert record["facebook"] is None
    assert not any("unknown-outcome" in key for key in state["alerts_sent"])

    # Definitive failure is retryable on the next run.
    fb_ok = FakeFacebook(post_ids=["fb-retry"])
    alert2 = FakeAlert()
    outcome2, path2 = _apply(tmp_path, tg=None, fb=fb_ok, alert=alert2)
    assert outcome2.item_state == "published"
    assert fb_ok.uploads == [PNG]
    assert fb_ok.posts == [("facebook text", ["photo-1"])]
    assert alert2.messages == []
    state2 = load_digest_state(path2)
    assert state2["last_weekly"] == PERIOD
    assert state2["publications"][0]["facebook"] == {
        "remote_id": "fb-retry",
        "published_at": NOW_ISO,
    }


def test_facebook_upload_5xx_is_failed_retryable_not_unknown_outcome(tmp_path: Path) -> None:
    fb_fail = FakeFacebook(
        upload_error=FacebookApiError(1, "upload 503", http_status=503, is_transient=True)
    )
    alert = FakeAlert()
    outcome, path = _apply(tmp_path, tg=None, fb=fb_fail, alert=alert)

    assert outcome.item_state == "partial"
    assert outcome.channels["facebook"]["state"] == "failed"
    assert outcome.channels["facebook"]["state"] != "unknown_outcome"
    assert outcome.alerts[0]["category"] == "channel_failed"
    assert fb_fail.uploads == []
    assert fb_fail.posts == []
    record = load_digest_state(path)["publications"][0]
    assert record["status"] == "partial"
    assert record["facebook"] is None
    assert not any("unknown-outcome" in key for key in load_digest_state(path)["alerts_sent"])

    fb_ok = FakeFacebook(post_ids=["fb-after-upload"])
    alert2 = FakeAlert()
    outcome2, path2 = _apply(tmp_path, tg=None, fb=fb_ok, alert=alert2)
    assert outcome2.item_state == "published"
    assert fb_ok.uploads == [PNG]
    assert fb_ok.posts == [("facebook text", ["photo-1"])]
    assert alert2.messages == []
    assert load_digest_state(path2)["publications"][0]["facebook"]["remote_id"] == "fb-after-upload"


# --------------------------------------------------------------------------- #
# p.4 — write-ahead in_flight intent and recovery
# --------------------------------------------------------------------------- #
def _intent(
    channel: str = "telegram",
    slot: str | None = None,
    *,
    revision: int = 1,
    sha: str = SHA_A,
) -> dict[str, Any]:
    return {
        "channel": channel,
        "slot": slot,
        "started_at": NOW_ISO,
        "run_id": RUN_ID,
        "revision": revision,
        "source_sha256": sha,
    }


def _seed_intent_state(
    tmp_path: Path,
    *,
    in_flight: dict[str, Any],
    telegram: Any = None,
    facebook: Any = None,
    record_status: str = "partial",
    last_weekly: str | None = None,
    revision: int = 1,
    sha: str = SHA_A,
    first_published_at: str | None = None,
) -> Path:
    path = tmp_path / "digest-state.json"
    state = empty_digest_state()
    record = ensure_publication(
        state,
        kind=KIND,
        period=PERIOD,
        revision=revision,
        source_sha256=sha,
        now_iso=NOW_ISO,
    )
    record.update(
        {
            "status": record_status,
            "telegram": telegram,
            "facebook": facebook,
            "first_published_at": first_published_at,
            "in_flight": in_flight,
        }
    )
    state["last_weekly"] = last_weekly
    write_digest_state(path, state)
    return path


class _JournalCheckingTelegram(FakeTelegram):
    """Fake Telegram that asserts the on-disk journal intent at sendPhoto time."""

    def __init__(self, journal_path: Path) -> None:
        super().__init__()
        self.journal_path = journal_path
        self.intents_at_send: list[dict[str, Any] | None] = []

    def send_photo(
        self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
    ) -> str:
        record = load_digest_state(self.journal_path)["publications"][0]
        self.intents_at_send.append(record.get("in_flight"))
        return super().send_photo(photo_bytes, caption)


class _JournalCheckingFacebook(FakeFacebook):
    """Fake Facebook recording the intent seen during upload vs create_post."""

    def __init__(self, journal_path: Path) -> None:
        super().__init__()
        self.journal_path = journal_path
        self.intents_at_upload: list[dict[str, Any] | None] = []
        self.intents_at_create: list[dict[str, Any] | None] = []

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        record = load_digest_state(self.journal_path)["publications"][0]
        self.intents_at_upload.append(record.get("in_flight"))
        return super().upload_unpublished_photo(image_bytes)

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        record = load_digest_state(self.journal_path)["publications"][0]
        self.intents_at_create.append(record.get("in_flight"))
        return super().create_post(message, photo_ids)


def test_fake_telegram_sees_in_flight_and_success_clears_it_atomically(tmp_path: Path) -> None:
    path = _state_path(tmp_path)
    tg = _JournalCheckingTelegram(path)
    outcome, _ = _apply(tmp_path, tg=tg, fb=None, alert=FakeAlert())

    assert outcome.item_state == "published"
    assert len(tg.intents_at_send) == 1
    assert tg.intents_at_send[0] == _intent("telegram", None)
    state = load_digest_state(path)
    record = state["publications"][0]
    assert "in_flight" not in record
    assert record["telegram"] == {"remote_id": "tg-1", "published_at": NOW_ISO}
    assert record["status"] == "published"
    assert state["last_weekly"] == PERIOD


def test_fake_series_sees_in_flight_for_followup_and_each_slot(tmp_path: Path) -> None:
    posts = {
        "summary": _confirmed_slot("101", "2026-12-25T19:30:00+02:00"),
        "gpv": _confirmed_slot("102", "2026-12-25T19:31:00+02:00"),
        "gpv_followup": None,
        "outages": None,
        "okrugs": None,
    }
    path = _seed_series_record(
        tmp_path,
        telegram_status="partial",
        posts=posts,
        remote_id="101",
        published_at=None,
        unknown_at=None,
        record_status="partial",
        first_published_at="2026-12-25T19:30:00+02:00",
    )

    class InspectingSeries(SeriesFakeTelegram):
        def __init__(self) -> None:
            super().__init__(photo_ids=["103", "104"], text_ids=["102b"])
            self.intents: list[tuple[str, str, dict[str, Any] | None]] = []

        def send_photo(
            self,
            photo_bytes: bytes,
            caption: str,
            *,
            disable_notification: bool = False,
        ) -> str:
            record = load_digest_state(path)["publications"][0]
            self.intents.append(("photo", caption, record.get("in_flight")))
            return super().send_photo(
                photo_bytes, caption, disable_notification=disable_notification
            )

        def send_message(self, text: str, *, disable_notification: bool = False) -> str:
            record = load_digest_state(path)["publications"][0]
            self.intents.append(("text", text, record.get("in_flight")))
            return super().send_message(text, disable_notification=disable_notification)

    tg = InspectingSeries()
    outcome, _ = _apply(
        tmp_path, materials=_series_materials_with_followup(), tg=tg, fb=None, alert=FakeAlert()
    )

    assert outcome.item_state == "published"
    assert [(kind, payload) for kind, payload, _intent_seen in tg.intents] == [
        ("text", "gpv detail followup"),
        ("photo", "caption outages"),
        ("photo", "caption okrugs"),
    ]
    assert [seen for _, _, seen in tg.intents] == [
        _intent("telegram", "gpv_followup"),
        _intent("telegram", "outages"),
        _intent("telegram", "okrugs"),
    ]
    record = _record(path)
    assert "in_flight" not in record
    assert record["telegram"]["posts"]["gpv_followup"]["remote_id"] == "102b"
    assert record["telegram"]["posts"]["outages"]["remote_id"] == "103"
    assert record["telegram"]["posts"]["okrugs"]["remote_id"] == "104"
    assert record["status"] == "published"


def test_fake_facebook_uploads_have_no_intent_and_create_post_does(tmp_path: Path) -> None:
    path = _state_path(tmp_path)
    fb = _JournalCheckingFacebook(path)
    outcome, _ = _apply(tmp_path, tg=None, fb=fb, alert=FakeAlert())

    assert outcome.item_state == "published"
    assert len(fb.intents_at_upload) == 1
    assert fb.intents_at_upload == [None]
    assert fb.intents_at_create == [_intent("facebook", None)]
    state = load_digest_state(path)
    record = state["publications"][0]
    assert "in_flight" not in record
    assert record["facebook"] == {"remote_id": "fb-1", "published_at": NOW_ISO}
    assert state["last_weekly"] == PERIOD


def test_result_write_failure_leaves_intent_and_next_runs_never_resend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _state_path(tmp_path)
    real_write = write_digest_state
    writes: list[Path] = []

    def fail_on_result_write(target: Path, payload: dict[str, Any]) -> None:
        writes.append(target)
        if len(writes) == 3:  # preflight, intent, then result
            raise OSError("disk full after successful sendPhoto")
        real_write(target, payload)

    monkeypatch.setattr("publisher.stats_digest_apply.write_digest_state", fail_on_result_write)
    tg = FakeTelegram(photo_ids=["tg-created"])
    alert = FakeAlert()
    outcome, _ = _apply(tmp_path, tg=tg, fb=None, alert=alert)

    assert outcome.item_state == "failed"
    assert outcome.error is not None and outcome.error.startswith("state_write:")
    assert len(writes) == 3
    assert len(tg.photos) == 1  # the visible post was created
    assert alert.messages == []
    # Disk has only the intent: no remote_id was persisted.
    disk = load_digest_state(path)
    record = disk["publications"][0]
    assert record["in_flight"] == _intent("telegram", None)
    assert record["telegram"] is None
    assert record["status"] == "partial"
    assert disk["last_weekly"] is None

    # Next run: recovery converts the target to unknown and does not sendPhoto.
    monkeypatch.undo()
    tg2 = FakeTelegram()
    alert2 = FakeAlert()
    recovered, _ = _apply(tmp_path, materials=None, tg=tg2, fb=None, alert=alert2)
    assert recovered.item_state == "unknown_outcome"
    assert tg2.photos == [] and tg2.messages == []
    assert len(alert2.messages) == 1
    assert "telegram" in alert2.messages[0]
    state2 = load_digest_state(path)
    record2 = state2["publications"][0]
    assert "in_flight" not in record2
    assert record2["telegram"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": NOW_ISO,
    }
    assert record2["status"] == "unknown_outcome"
    assert state2["last_weekly"] is None

    # And the run after that also never resends; the alert is deduped.
    tg3 = FakeTelegram()
    alert3 = FakeAlert()
    again, _ = _apply(tmp_path, materials=None, tg=tg3, fb=None, alert=alert3)
    assert again.item_state == "unknown_outcome"
    assert tg3.photos == [] and tg3.messages == []
    assert alert3.messages == []
    assert again.alerts[0]["status"] == "deduped"


def test_process_crash_after_api_response_keeps_intent_and_recovers_unknown(
    tmp_path: Path,
) -> None:
    class CrashAfterSend(FakeTelegram):
        def send_photo(
            self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
        ) -> str:
            super().send_photo(photo_bytes, caption)
            raise SystemExit("runner died after Telegram accepted the post")

    with pytest.raises(SystemExit):
        _apply(tmp_path, tg=CrashAfterSend(), fb=None, alert=FakeAlert())

    path = _state_path(tmp_path)
    crash_state = load_digest_state(path)
    crash_record = crash_state["publications"][0]
    assert crash_record["in_flight"] == _intent("telegram", None)
    assert crash_record["telegram"] is None
    assert crash_record["status"] == "partial"

    tg = FakeTelegram()
    alert = FakeAlert()
    outcome, _ = _apply(tmp_path, materials=None, tg=tg, fb=None, alert=alert)
    assert outcome.item_state == "unknown_outcome"
    assert tg.photos == [] and tg.messages == []
    assert len(alert.messages) == 1
    record = _record(path)
    assert "in_flight" not in record
    assert record["telegram"]["status"] == "unknown_outcome"
    assert record["status"] == "unknown_outcome"


def test_series_recovery_marks_only_in_flight_followup_slot_unknown(tmp_path: Path) -> None:
    posts = {
        "summary": _confirmed_slot("101", "2026-12-25T19:30:00+02:00"),
        "gpv": _confirmed_slot("102", "2026-12-25T19:31:00+02:00"),
        "gpv_followup": None,
        "outages": None,
        "okrugs": None,
    }
    path = _seed_intent_state(
        tmp_path,
        in_flight=_intent("telegram", "gpv_followup"),
        telegram={
            "status": "partial",
            "remote_id": "101",
            "published_at": None,
            "unknown_at": None,
            "posts": posts,
        },
        record_status="partial",
        first_published_at="2026-12-25T19:30:00+02:00",
    )
    tg = SeriesFakeTelegram()
    alert = FakeAlert()
    outcome, _ = _apply(
        tmp_path, materials=_series_materials_with_followup(), tg=tg, fb=None, alert=alert
    )

    assert outcome.item_state == "unknown_outcome"
    assert tg.events == []
    assert len(alert.messages) == 1
    assert "telegram:gpv_followup" in alert.messages[0]
    record = _record(path)
    assert "in_flight" not in record
    assert record["telegram"]["posts"]["summary"] == posts["summary"]
    assert record["telegram"]["posts"]["gpv"] == posts["gpv"]
    assert record["telegram"]["posts"]["gpv_followup"] == {
        "remote_id": None,
        "status": "unknown_outcome",
        "unknown_at": NOW_ISO,
    }
    assert record["telegram"]["posts"]["outages"] is None
    assert record["telegram"]["posts"]["okrugs"] is None
    assert record["telegram"]["status"] == "unknown_outcome"
    assert record["telegram"]["unknown_at"] == NOW_ISO
    assert record["status"] == "unknown_outcome"
    assert record["first_published_at"] == "2026-12-25T19:30:00+02:00"
    assert load_digest_state(path)["last_weekly"] is None

    before = path.read_bytes()
    tg2 = SeriesFakeTelegram()
    alert2 = FakeAlert()
    again, _ = _apply(
        tmp_path, materials=_series_materials_with_followup(), tg=tg2, fb=None, alert=alert2
    )
    assert again.item_state == "unknown_outcome"
    assert tg2.events == []
    assert alert2.messages == []
    assert path.read_bytes() == before


def test_dry_run_in_flight_reports_would_send_unknown_without_writing(tmp_path: Path) -> None:
    path = _seed_intent_state(
        tmp_path,
        in_flight=_intent("telegram", None),
    )
    before = path.read_bytes()
    tg = FakeTelegram()
    alert = FakeAlert()
    outcome, _ = _apply(tmp_path, dry_run=True, materials=None, tg=tg, fb=None, alert=alert)

    assert outcome.item_state == "unknown_outcome"
    assert outcome.would_publish is False
    assert outcome.state_changed is False
    assert outcome.channels["telegram"]["state"] == "unknown_outcome"
    assert len(outcome.alerts) == 1
    assert outcome.alerts[0]["category"] == "unknown_outcome"
    assert outcome.alerts[0]["status"] == "would_send"
    assert alert.messages == []
    assert tg.photos == [] and tg.messages == []
    assert path.read_bytes() == before
    assert load_digest_state(path)["last_weekly"] is None


def test_confirmed_in_flight_is_cleared_and_pending_channel_continues(tmp_path: Path) -> None:
    path = _seed_intent_state(
        tmp_path,
        in_flight=_intent("telegram", None),
        telegram=_confirmed_slot("tg-old", "2026-12-25T19:30:00+02:00"),
        facebook=None,
        record_status="partial",
        first_published_at="2026-12-25T19:30:00+02:00",
    )
    tg = FakeTelegram()
    fb = FakeFacebook(post_ids=["fb-new"])
    alert = FakeAlert()
    outcome, _ = _apply(tmp_path, tg=tg, fb=fb, alert=alert)

    assert outcome.item_state == "published"
    assert tg.photos == [] and tg.messages == []
    assert fb.posts == [("facebook text", ["photo-1"])]
    assert alert.messages == []
    record = _record(path)
    assert "in_flight" not in record
    assert record["telegram"]["remote_id"] == "tg-old"
    assert record["facebook"]["remote_id"] == "fb-new"
    assert record["status"] == "published"
    assert load_digest_state(path)["last_weekly"] == PERIOD


def test_intent_write_failure_calls_no_channel_and_leaves_no_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    label_dir = tmp_path / "telegram"
    label_dir.mkdir()
    real_write = write_digest_state
    calls: list[int] = []

    def fail_on_intent(target: Path, payload: dict[str, Any]) -> None:
        calls.append(1)
        if len(calls) == 2:  # preflight then intent
            raise OSError("disk full before sendPhoto")
        real_write(target, payload)

    monkeypatch.setattr("publisher.stats_digest_apply.write_digest_state", fail_on_intent)
    tg = FakeTelegram()
    alert = FakeAlert()
    outcome, path = _apply(label_dir, tg=tg, fb=None, alert=alert)

    assert outcome.item_state == "failed"
    assert outcome.error is not None and outcome.error.startswith("state_write:")
    assert calls == [1, 1]
    assert tg.photos == [] and tg.messages == []
    assert alert.messages == []
    disk = load_digest_state(path)
    record = disk["publications"][0]
    assert "in_flight" not in record
    assert record["telegram"] is None
    assert disk["last_weekly"] is None


def test_facebook_intent_write_failure_after_uploads_skips_create_post(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_write = write_digest_state
    calls: list[int] = []

    def fail_on_intent(target: Path, payload: dict[str, Any]) -> None:
        calls.append(1)
        if len(calls) == 2:  # preflight then intent (uploads do not write state)
            raise OSError("disk full before create_post")
        real_write(target, payload)

    monkeypatch.setattr("publisher.stats_digest_apply.write_digest_state", fail_on_intent)
    fb = FakeFacebook(post_ids=["fb-never"])
    alert = FakeAlert()
    outcome, path = _apply(tmp_path, tg=None, fb=fb, alert=alert)

    assert outcome.item_state == "failed"
    assert outcome.error is not None and outcome.error.startswith("state_write:")
    assert len(calls) == 2
    assert fb.uploads == [PNG]  # unpublished orphan photos are allowed
    assert fb.posts == []  # create_post was NOT called
    assert alert.messages == []
    record = _record(path)
    assert "in_flight" not in record
    assert record["facebook"] is None

    # Next run retries the channel from the beginning (no intent existed).
    monkeypatch.undo()
    fb2 = FakeFacebook(post_ids=["fb-after"])
    outcome2, _ = _apply(tmp_path, tg=None, fb=fb2, alert=FakeAlert())
    assert outcome2.item_state == "published"
    assert fb2.uploads == [PNG]
    assert fb2.posts == [("facebook text", ["photo-1"])]


def test_facebook_create_failure_after_intent_does_not_reupload_next_run(
    tmp_path: Path,
) -> None:
    class InspectingAmbiguousFacebook(_JournalCheckingFacebook):
        def create_post(self, message: str, photo_ids: list[str]) -> str:
            record = load_digest_state(self.journal_path)["publications"][0]
            self.intents_at_create.append(record.get("in_flight"))
            raise FacebookUnknownOutcome("create outcome unknown: server error")

    path = _state_path(tmp_path)
    fb = InspectingAmbiguousFacebook(path)
    outcome, _ = _apply(tmp_path, tg=None, fb=fb, alert=FakeAlert())

    assert outcome.item_state == "unknown_outcome"
    assert fb.intents_at_upload == [None]
    assert fb.intents_at_create == [_intent("facebook", None)]
    record = _record(path)
    assert "in_flight" not in record
    assert record["facebook"]["status"] == "unknown_outcome"

    fb2 = FakeFacebook()
    alert2 = FakeAlert()
    outcome2, _ = _apply(tmp_path, tg=None, fb=fb2, alert=alert2)
    assert outcome2.item_state == "unknown_outcome"
    assert fb2.uploads == [] and fb2.posts == []
    assert alert2.messages == []


def test_recovery_write_failure_keeps_intent_on_disk_and_retries_next_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _seed_intent_state(
        tmp_path,
        in_flight=_intent("telegram", None),
    )
    before = path.read_bytes()

    def fail_recovery(target: Path, payload: dict[str, Any]) -> None:
        raise OSError("disk full during recovery")

    monkeypatch.setattr("publisher.stats_digest_apply.write_digest_state", fail_recovery)
    tg = FakeTelegram()
    alert = FakeAlert()
    outcome, _ = _apply(tmp_path, materials=None, tg=tg, fb=None, alert=alert)

    assert outcome.item_state == "failed"
    assert outcome.error is not None and "disk full during recovery" in outcome.error
    assert tg.photos == [] and tg.messages == []
    assert path.read_bytes() == before
    assert _record(path)["in_flight"] == _intent("telegram", None)

    monkeypatch.undo()
    tg2 = FakeTelegram()
    alert2 = FakeAlert()
    outcome2, _ = _apply(tmp_path, materials=None, tg=tg2, fb=None, alert=alert2)
    assert outcome2.item_state == "unknown_outcome"
    assert tg2.photos == [] and tg2.messages == []
    record = _record(path)
    assert "in_flight" not in record
    assert record["telegram"]["status"] == "unknown_outcome"
