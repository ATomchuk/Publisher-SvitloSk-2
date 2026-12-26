"""Facebook planner tests with a fake client (TZ sections 4.3, 6.4).

Traceability: INV-TEL-002, REQ-FB-001, REQ-FB-004, REQ-FB-005, REQ-FB-006,
REQ-STATE-005
"""

import hashlib
from datetime import date, datetime
from pathlib import Path

import pytest
from PIL import Image

import publisher.facebook_apply as facebook_apply
import publisher.facebook_materials as facebook_materials
from publisher.daylog import event_to_record
from publisher.facebook_apply import (
    FacebookOutcome,
    apply_facebook,
    finalize_day_facebook,
    retry_pending_cleanup,
)
from publisher.facebook_client import FacebookUnknownOutcome
from publisher.facebook_materials import DesiredFacebook, build_facebook_desireds
from publisher.model import Address, AddressSlice, Event, Territory, parse_profile
from publisher.runner import run_core
from publisher.source import FixtureFetcher, SourceClient
from publisher.state import empty_state
from publisher.timectx import KYIV, RunContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

CTX = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))


class FakeFacebookClient:
    def __init__(self) -> None:
        self.uploads: list[bytes] = []
        self.posts: list[tuple[str, list[str]]] = []
        self.edits: list[tuple[str, str]] = []
        self.deletes: list[str] = []
        self.next_photo = 100
        self.next_post = 200
        self.unknown_on_upload: int | None = None  # 1-based upload number

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        self.uploads.append(image_bytes)
        if self.unknown_on_upload == len(self.uploads):
            raise FacebookUnknownOutcome("timeout on upload")
        self.next_photo += 1
        return f"photo-{self.next_photo}"

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        self.posts.append((message, list(photo_ids)))
        self.next_post += 1
        return f"111_{self.next_post}"

    def edit_post(self, post_id: str, message: str) -> None:
        self.edits.append((post_id, message))

    def delete_post(self, post_id: str) -> None:
        self.deletes.append(post_id)


def _desired(
    key: str = "facebook:gpv:2026-12-11",
    message: str = "caption",
    images: tuple[bytes, ...] = (b"img1", b"img2"),
    role: str = "gpv",
    part: int | None = None,
) -> DesiredFacebook:
    image_hashes = tuple(hashlib.sha256(data).hexdigest() for data in images)
    digest = hashlib.sha256()
    digest.update(message.encode("utf-8"))
    for image_hash in image_hashes:
        digest.update(b"\0")
        digest.update(image_hash.encode("ascii"))
    return DesiredFacebook(
        material_key=key,
        role=role,
        target_date=date(2026, 12, 11),
        message=message,
        images=images,
        image_hashes=image_hashes,
        content_hash=digest.hexdigest(),
        source_datasets=("gpv/today",),
        design_version="1.8",
        part=part,
    )


def _record(state: dict, key: str) -> dict:
    return next(m for m in state["materials"] if m["material_key"] == key)


def test_create_then_repeat_is_noop_and_schema_valid() -> None:
    state = empty_state()
    client = FakeFacebookClient()
    desired = _desired()
    first = apply_facebook(desireds=[desired], state=state, client=client, ctx=CTX, dry_run=False)
    assert first.created == 1
    record = _record(state, desired.material_key)
    assert record["remote_id"] == "111_201"
    assert record["remote_ids"] == ["photo-101", "photo-102"]
    assert record["op_state"] == "active"

    uploads_before = len(client.uploads)
    second = apply_facebook(desireds=[desired], state=state, client=client, ctx=CTX, dry_run=False)
    assert second.skipped == 1
    assert len(client.uploads) == uploads_before


def test_message_only_change_edits_in_place() -> None:
    state = empty_state()
    client = FakeFacebookClient()
    apply_facebook(desireds=[_desired()], state=state, client=client, ctx=CTX, dry_run=False)
    changed = _desired(message="caption v2")
    outcome = apply_facebook(desireds=[changed], state=state, client=client, ctx=CTX, dry_run=False)
    assert outcome.edited == 1
    assert client.edits == [("111_201", "caption v2")]
    assert len(client.uploads) == 2  # no new uploads


def test_image_change_replaces_transactionally() -> None:
    state = empty_state()
    client = FakeFacebookClient()
    apply_facebook(desireds=[_desired()], state=state, client=client, ctx=CTX, dry_run=False)
    changed = _desired(images=(b"img1", b"img2-changed"))
    outcome = apply_facebook(desireds=[changed], state=state, client=client, ctx=CTX, dry_run=False)
    assert outcome.edited == 1
    assert client.deletes == ["111_201"]
    record = _record(state, changed.material_key)
    assert record["remote_id"] == "111_202"
    assert record["previous_ids"] == ["111_201"]


def test_unknown_creation_is_never_resent() -> None:
    state = empty_state()
    client = FakeFacebookClient()
    client.unknown_on_upload = 2
    desired = _desired()
    first = apply_facebook(desireds=[desired], state=state, client=client, ctx=CTX, dry_run=False)
    assert first.unknown == [desired.material_key]
    record = _record(state, desired.material_key)
    assert record["op_state"] == "unknown_outcome"
    assert record["remote_ids"] == ["photo-101"]

    uploads_before = len(client.uploads)
    second = apply_facebook(desireds=[desired], state=state, client=client, ctx=CTX, dry_run=False)
    # ADR-0004: unknown outcome is terminal (manual reconciliation), not a data freeze.
    assert second.unknown == [desired.material_key]
    assert second.frozen == []
    assert len(client.uploads) == uploads_before


def test_facebook_texts_have_no_telegram_continuation_markers() -> None:
    """FB is a single post: no Telegram split markers or repeated trailers."""
    fetcher = FixtureFetcher(FIXTURES)
    ctx_pm = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    snapshot = SourceClient(fetcher, fetcher).collect(ctx_pm)
    from publisher.model import parse_address_slice, parse_gpv_slice, parse_profile

    address_slices = {
        key: parse_address_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if item.usable and item.payload is not None and not key.startswith("gpv/")
    }
    gpv_slices = {
        key: parse_gpv_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if key.startswith("gpv/") and item.integrity_ok and item.payload is not None
    }
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    desireds, _frozen = build_facebook_desireds(
        snapshot=snapshot,
        address_slices=address_slices,
        gpv_slices=gpv_slices,
        profile=profile,
        ctx=ctx_pm,
        existing_records={},
    )
    assert desireds
    for desired in desireds:
        assert "продовження" not in desired.message
    forecast = next(d for d in desireds if "forecast_post" in d.material_key)
    assert forecast.message.count("Попередні дані, можливі зміни") == 1
    assert forecast.message.startswith("Журнал знеструмлень на 12.12.2026 субота ПРОГНОЗ.")
    today_text = next(d for d in desireds if "cover_post" in d.material_key)
    assert today_text.message.startswith("Журнал знеструмлень на 11.12.2026 п’ятниця.\nПланові:")
    # Emergency blocks mirror the Telegram blockquote rail with a left bar;
    # the summary header lines stay unmarked (owner decision 15.12.2026).
    assert "\nАварійні:" in today_text.message
    assert "▎ Аварійні:" not in today_text.message
    emergency_lines = [
        line for line in today_text.message.splitlines() if "АВАРІЙНІ ЗНЕСТРУМЛЕННЯ" in line
    ]
    assert all(line.startswith("▎ ") for line in emergency_lines)
    planned_lines = [
        line for line in today_text.message.splitlines() if "ПЛАНОВІ ЗНЕСТРУМЛЕННЯ" in line
    ]
    assert planned_lines and all(not line.startswith("▎") for line in planned_lines)
    today_gpv = next(d for d in desireds if d.material_key == "facebook:gpv:2026-12-11")
    assert today_gpv.message == "Графік погодинних відключень на 11.12.2026 (п’ятниця)."
    # The tomorrow carousel is keyed in its own forecast space; with the
    # fixtures' waiting GPV it is simply absent, so assert on whatever exists.
    forecast_gpvs = [d for d in desireds if d.material_key.startswith("facebook:forecast_gpv:")]
    assert all("Попередні дані, можливі зміни." in d.message for d in forecast_gpvs)


def test_empty_day_facebook_post_gets_telegram_no_outages_text(monkeypatch) -> None:
    """REQ-FB-006: a valid empty day gets the same short text as Telegram."""
    fetcher = FixtureFetcher(FIXTURES)
    ctx_pm = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    snapshot = SourceClient(fetcher, fetcher).collect(ctx_pm)
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    address_slices = {
        "emergency/today": AddressSlice("emergency/today", "2026-12-11", "ok", ()),
        "planned/today": AddressSlice("planned/today", "2026-12-11", "ok", ()),
        "emergency/tomorrow": AddressSlice("emergency/tomorrow", "2026-12-12", "ok", ()),
        "planned/tomorrow": AddressSlice("planned/tomorrow", "2026-12-12", "ok", ()),
    }
    monkeypatch.setattr(
        facebook_materials,
        "render_facebook_cover",
        lambda *args, **kwargs: Image.new("RGB", (10, 10), "white"),
    )
    desireds, _frozen = build_facebook_desireds(
        snapshot=snapshot,
        address_slices=address_slices,
        gpv_slices={},
        profile=profile,
        ctx=ctx_pm,
        existing_records={},
    )
    today_text = next(d for d in desireds if d.material_key == "facebook:cover_post:2026-12-11")
    assert today_text.message == (
        "Журнал знеструмлень на 11.12.2026 п’ятниця.\n\nСтаном на 13:00 знеструмлень немає."
    )
    forecast = next(d for d in desireds if d.material_key == "facebook:forecast_post:2026-12-12")
    assert "Станом на" not in forecast.message
    assert forecast.message.endswith("Попередні дані, можливі зміни.")


def test_runner_dry_run_plans_facebook_without_calls() -> None:
    """Afternoon dry-run: today text+carousel and forecast text are planned;

    the waiting tomorrow GPV is expected until evening — not frozen.
    """
    fetcher = FixtureFetcher(FIXTURES)
    ctx_pm = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    run = run_core(source=SourceClient(fetcher, fetcher), ctx=ctx_pm, mode="dry-run")
    assert run.facebook_outcome is not None
    assert run.facebook_outcome.created == 3
    assert run.report["outputs"]["facebook"]["created"] == 3
    assert "facebook:forecast_gpv:2026-12-12" not in run.report["frozen_materials"]
    assert not [k for k in run.report["frozen_materials"] if k.startswith("facebook:")]


def test_dry_run_plans_without_client_calls() -> None:
    state = empty_state()
    client = FakeFacebookClient()
    outcome = apply_facebook(
        desireds=[_desired()], state=state, client=client, ctx=CTX, dry_run=True
    )
    assert outcome.created == 1
    assert client.uploads == [] and client.posts == []
    assert state["materials"] == []


def test_long_facebook_text_splits_into_two_posts(monkeypatch) -> None:
    """A message above the Facebook limit becomes two posts, not a freeze."""
    fetcher = FixtureFetcher(FIXTURES)
    ctx_pm = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    snapshot = SourceClient(fetcher, fetcher).collect(ctx_pm)
    from publisher.model import parse_address_slice, parse_profile

    address_slices = {
        key: parse_address_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if item.usable and item.payload is not None and not key.startswith("gpv/")
    }
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    monkeypatch.setattr(
        facebook_materials,
        "render_facebook_cover",
        lambda *args, **kwargs: Image.new("RGB", (10, 10), "white"),
    )

    def build(limit: int) -> tuple[list[DesiredFacebook], list[str]]:
        monkeypatch.setattr(facebook_materials, "FACEBOOK_TEXT_LIMIT", limit)
        return facebook_materials.build_facebook_desireds(
            snapshot=snapshot,
            address_slices=address_slices,
            gpv_slices={},
            profile=profile,
            ctx=ctx_pm,
            existing_records={},
        )

    full_desireds, _ = build(63206)
    full_message = next(
        d for d in full_desireds if d.target_date == ctx_pm.today and d.role == "cover"
    ).message
    desireds, frozen = build(1000)
    covers = [d for d in desireds if d.target_date == ctx_pm.today and d.role == "cover"]
    assert [d.material_key for d in covers] == [
        "facebook:cover_post:2026-12-11",
        "facebook:cover_post:2026-12-11:part2",
    ]
    assert [d.part for d in covers] == [1, 2]
    assert all(len(d.message) <= 1000 for d in covers)
    assert covers[0].images and not covers[1].images
    assert "продовження 1/2" in covers[0].message
    assert "продовження 2/2" in covers[1].message
    assert not any(key.startswith("facebook:cover_post") for key in frozen)
    joined = "\n".join(d.message for d in covers)
    for line in full_message.splitlines():
        if line.startswith(("- ", "▎ - ")):
            assert line in joined


def test_split_facebook_posts_create_and_remove_stale_part() -> None:
    state = empty_state()
    client = FakeFacebookClient()
    first = _desired(
        key="facebook:cover_post:2026-12-11",
        message="part one",
        images=(b"cover",),
        role="cover",
    )
    second = _desired(
        key="facebook:cover_post:2026-12-11:part2",
        message="part two",
        images=(),
        role="cover",
        part=2,
    )
    created = apply_facebook(
        desireds=[first, second],
        state=state,
        client=client,
        ctx=CTX,
        dry_run=False,
    )
    assert created.created == 2
    assert len(client.posts[0][1]) == 1
    assert client.posts[1][1] == []
    assert _record(state, first.material_key)["part"] is None
    assert _record(state, second.material_key)["part"] == 2
    second_remote_id = _record(state, second.material_key)["remote_id"]

    shortened = apply_facebook(desireds=[first], state=state, client=client, ctx=CTX, dry_run=False)
    assert shortened.deleted == 1
    assert client.deletes == [second_remote_id]
    assert all(m["material_key"] != second.material_key for m in state["materials"])


def test_unknown_outcome_is_terminal_not_frozen() -> None:
    """ADR-0004: uncertain creation is never retried blindly, never called frozen."""
    state = empty_state()
    state["materials"] = [
        {
            "material_key": "facebook:cover_post:2026-12-11",
            "channel": "facebook",
            "target_date": "2026-12-11",
            "role": "cover",
            "content_hash": "0" * 64,
            "op_state": "unknown_outcome",
            "remote_id": None,
        }
    ]
    client = FakeFacebookClient()
    outcome = apply_facebook(
        desireds=[_desired(key="facebook:cover_post:2026-12-11")],
        state=state,
        client=client,
        ctx=CTX,
        dry_run=False,
    )
    assert outcome.unknown == ["facebook:cover_post:2026-12-11"]
    assert outcome.frozen == []
    assert client.uploads == [] and client.posts == []


def test_pending_cleanup_deletes_old_posts_and_restores_active() -> None:
    """ADR-0004: a failed delete of the superseded post is retried."""
    state = empty_state()
    state["materials"] = [
        {
            "material_key": "facebook:gpv:2026-12-11",
            "channel": "facebook",
            "target_date": "2026-12-11",
            "role": "gpv",
            "content_hash": "0" * 64,
            "op_state": "cleanup_pending",
            "previous_ids": ["old-1"],
            "cleanup_attempts": 0,
        }
    ]
    client = FakeFacebookClient()
    outcome = FacebookOutcome()
    retry_pending_cleanup(state=state, client=client, outcome=outcome)
    assert client.deletes == ["old-1"]
    assert outcome.deleted == 1
    record = state["materials"][0]
    assert record["op_state"] == "active"
    assert record["previous_ids"] == []


def _logged_event(uid: str, *, kind: str = "planned", street: str = "вул. Миру") -> dict:
    event = Event(
        event_uid=uid,
        event_id=uid,
        kind=kind,
        state="completed",
        is_overdue=False,
        starts_at=datetime(2026, 12, 10, 9, 0, tzinfo=KYIV),
        ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KYIV),
        resolved_at=None,
        territory=Territory(
            community_id="UA68040390000011141",
            settlement_id="UA68040390010084208",
            settlement="м. Старокостянтинів",
            unit_type="administrative_center",
            okrug_id=None,
            okrug_name=None,
        ),
        addresses=(
            Address(street=street, houses=("1",), houses_display="1", address_status="verified"),
        ),
        changes=(),
    )
    return event_to_record(event)


def _finalize_state(started_at: str) -> dict:
    state = empty_state()
    state["day_log"] = [
        {
            "date": "2026-12-10",
            "category": "planned",
            "event_uid": "pl-a",
            "event": _logged_event("pl-a"),
            "first_seen_at": "2026-12-10T09:00:00+02:00",
            "last_seen_at": "2026-12-10T20:00:00+02:00",
        }
    ]
    state["day_log_started_at"] = started_at
    state["materials"] = [
        {
            "material_key": "facebook:cover_post:2026-12-10",
            "channel": "facebook",
            "target_date": "2026-12-10",
            "role": "cover",
            "content_hash": "0" * 64,
            "op_state": "active",
            "remote_id": "500",
            "last_text": "Журнал знеструмлень на 10.12.2026 четвер.",
        },
        {
            "material_key": "facebook:gpv:2026-12-10",
            "channel": "facebook",
            "target_date": "2026-12-10",
            "role": "gpv",
            "content_hash": "0" * 64,
            "op_state": "active",
            "remote_id": "501",
        },
    ]
    return state


def test_finalize_day_facebook_rebuilds_post_and_archives() -> None:
    """ADR-0004: the closed Facebook day post becomes the full day record."""
    state = _finalize_state("2026-12-09T00:05:00+02:00")
    client = FakeFacebookClient()
    ctx_after_midnight = RunContext.fix(now=datetime(2026, 12, 11, 0, 10, tzinfo=KYIV))
    outcome = finalize_day_facebook(
        state=state, client=client, ctx=ctx_after_midnight, profile=None
    )
    assert outcome is not None
    assert len(client.edits) == 1
    post_id, message = client.edits[0]
    assert post_id == "500"
    assert message.startswith("Журнал знеструмлень на 10.12.2026")
    assert "вул. Миру" in message
    cover = next(
        m for m in state["materials"] if m["material_key"] == "facebook:cover_post:2026-12-10"
    )
    assert cover["op_state"] == "archived"
    gpv = next(m for m in state["materials"] if m["material_key"] == "facebook:gpv:2026-12-10")
    assert gpv["op_state"] == "archived"


def test_finalize_day_facebook_falls_back_when_log_incomplete() -> None:
    """A day not covered by the log keeps the post as it is (migration path)."""
    state = _finalize_state("2026-12-10T10:48:00+02:00")
    client = FakeFacebookClient()
    ctx_after_midnight = RunContext.fix(now=datetime(2026, 12, 11, 0, 10, tzinfo=KYIV))
    outcome = finalize_day_facebook(
        state=state, client=client, ctx=ctx_after_midnight, profile=None
    )
    assert outcome is None
    assert client.edits == []


def test_finalize_day_facebook_archives_empty_day_posts() -> None:
    """REQ-STATE-005: an empty day archives its day post and carousel at rollover."""
    state = _finalize_state("2026-12-09T00:05:00+02:00")
    state["day_log"] = []
    client = FakeFacebookClient()
    ctx_after_midnight = RunContext.fix(now=datetime(2026, 12, 11, 0, 10, tzinfo=KYIV))
    outcome = finalize_day_facebook(
        state=state, client=client, ctx=ctx_after_midnight, profile=None
    )
    assert outcome is not None
    assert client.edits == [] and client.posts == [] and client.deletes == []
    cover = next(
        m for m in state["materials"] if m["material_key"] == "facebook:cover_post:2026-12-10"
    )
    gpv = next(m for m in state["materials"] if m["material_key"] == "facebook:gpv:2026-12-10")
    assert cover["op_state"] == "archived" and cover["op_reason"] == "day closed"
    assert gpv["op_state"] == "archived" and gpv["op_reason"] == "day closed"


def test_finalize_day_facebook_creates_missing_continuation_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _finalize_state("2026-12-09T00:05:00+02:00")
    client = FakeFacebookClient()
    ctx_after_midnight = RunContext.fix(now=datetime(2026, 12, 11, 0, 10, tzinfo=KYIV))
    monkeypatch.setattr(
        facebook_apply,
        "build_facebook_history_parts",
        lambda **kwargs: ["Final one", "Final two"],
    )
    outcome = finalize_day_facebook(
        state=state, client=client, ctx=ctx_after_midnight, profile=None
    )
    assert outcome is not None
    assert outcome.edited == 1
    assert outcome.created == 1
    assert client.edits == [("500", "Final one")]
    assert client.posts == [("Final two", [])]
    assert _record(state, "facebook:cover_post:2026-12-10")["op_state"] == "archived"
    continuation = _record(state, "facebook:cover_post:2026-12-10:part2")
    assert continuation["op_state"] == "archived"
    assert continuation["part"] == 2


def test_finalize_day_facebook_deletes_extra_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _finalize_state("2026-12-09T00:05:00+02:00")
    state["materials"].append(
        {
            "material_key": "facebook:cover_post:2026-12-10:part2",
            "channel": "facebook",
            "target_date": "2026-12-10",
            "role": "cover",
            "part": 2,
            "content_hash": "0" * 64,
            "op_state": "active",
            "remote_id": "502",
            "last_text": "old continuation",
        }
    )
    client = FakeFacebookClient()
    ctx_after_midnight = RunContext.fix(now=datetime(2026, 12, 11, 0, 10, tzinfo=KYIV))
    monkeypatch.setattr(
        facebook_apply,
        "build_facebook_history_parts",
        lambda **kwargs: ["Final one"],
    )
    outcome = finalize_day_facebook(
        state=state, client=client, ctx=ctx_after_midnight, profile=None
    )
    assert outcome is not None
    assert client.deletes == ["502"]
    assert outcome.deleted == 1
    assert all(
        m["material_key"] != "facebook:cover_post:2026-12-10:part2" for m in state["materials"]
    )


def test_upload_transport_error_freezes_without_crashing_or_unknown() -> None:
    """Upload transport loss occurs before create_post: freeze cleanly, not unknown_outcome."""
    import requests

    class TransportFailUploadClient(FakeFacebookClient):
        def upload_unpublished_photo(self, image_bytes: bytes) -> str:
            raise requests.ConnectionError("upload timeout")

    state = empty_state()
    desired = _desired()
    client = TransportFailUploadClient()
    outcome = apply_facebook(desireds=[desired], state=state, client=client, ctx=CTX, dry_run=False)
    assert outcome.frozen == [desired.material_key]
    assert outcome.unknown == []
    assert client.posts == []
    record = _record(state, desired.material_key)
    assert record["op_state"] == "frozen"
    assert record["last_error"] == "facebook transport: ConnectionError"
