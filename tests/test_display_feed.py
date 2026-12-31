"""Display channel (display 1.0) builder and runner integration tests.

Traceability: REQ-FEED-001, REQ-FEED-006, REQ-FEED-009, INV-SRC-001, INV-SRC-004
"""

import json
import shutil
from datetime import datetime
from pathlib import Path

from publisher.canonical import sha256_of_dataset
from publisher.display_feed import (
    DISPLAY_SCHEMA,
    DISPLAY_TODAY_KEY,
    DISPLAY_TOMORROW_KEY,
    build_display,
    display_alert_keys,
    read_existing_display,
    write_display,
)
from publisher.model import (
    Address,
    AddressSlice,
    Event,
    Profile,
    SettlementInfo,
    Territory,
    parse_address_slice,
    parse_profile,
    parse_subqueue_tree,
)
from publisher.runner import run_core
from publisher.source import DatasetResult, FixtureFetcher, SourceClient, SourceSnapshot
from publisher.state import FileStateStore
from publisher.timectx import KYIV, RunContext
from publisher.validation import SchemaValidator

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
VALIDATOR = SchemaValidator()
CTX_AM = RunContext.fix(now=datetime(2026, 12, 11, 8, 30, tzinfo=KYIV))
CTX_AM_LATER = RunContext.fix(now=datetime(2026, 12, 11, 9, 45, tzinfo=KYIV))


def _make_profile() -> Profile:
    return Profile(
        community_id="UA68040390000011141",
        community_name="Старокостянтинівська міська територіальна громада",
        settlements={
            "UA68040390010084208": SettlementInfo(
                settlement_id="UA68040390010084208",
                name="Старокостянтинів",
                prefix="м.",
                profile_type="city",
                okrug_id=None,
                okrug_name=None,
            ),
            "UA68040390150091945": SettlementInfo(
                settlement_id="UA68040390150091945",
                name="Грибенинка",
                prefix="с.",
                profile_type="village",
                okrug_id="samchyky",
                okrug_name="Самчиківський старостинський округ",
            ),
            "UA68040390180015357": SettlementInfo(
                settlement_id="UA68040390180015357",
                name="Губча",
                prefix="с.",
                profile_type="village",
                okrug_id="baglai",
                okrug_name="Баглаївський старостинський округ",
            ),
            "UA68040390240069418": SettlementInfo(
                settlement_id="UA68040390240069418",
                name="Загірне",
                prefix="с.",
                profile_type="village",
                okrug_id="baglai",
                okrug_name="Баглаївський старостинський округ",
            ),
        },
    )


def _make_event(
    uid: str,
    *,
    kind: str,
    state: str,
    sid: str,
    settlement: str,
    unit_type: str = "starostynskyi_okrug",
    okrug_id: str | None = None,
    okrug_name: str | None = None,
    starts_at: datetime,
    ends_at: datetime | None,
    is_overdue: bool = False,
    addresses: tuple[Address, ...] = (),
    changes: tuple[dict, ...] = (),
) -> Event:
    return Event(
        event_uid=uid,
        event_id=uid,
        kind=kind,
        state=state,
        is_overdue=is_overdue,
        starts_at=starts_at,
        ends_at=ends_at,
        resolved_at=None if state in {"active", "upcoming"} else starts_at,
        territory=Territory(
            community_id="UA68040390000011141",
            settlement_id=sid,
            settlement=settlement,
            unit_type=unit_type,
            okrug_id=okrug_id,
            okrug_name=okrug_name,
        ),
        addresses=addresses,
        changes=changes,
    )


def _ok_result(key: str, gen_at: str) -> DatasetResult:
    return DatasetResult(
        key=key,
        status="ok",
        manifest_status="ok",
        usable=True,
        payload={"generated_at": gen_at},
    )


def _snapshot_and_slices(root: Path, ctx: RunContext):
    fetcher = FixtureFetcher(root)
    snapshot = SourceClient(fetcher, fetcher).collect(ctx)
    slices = {
        key: parse_address_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if item.usable and item.payload is not None and not key.startswith("gpv/")
    }
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    return snapshot, slices, profile


def test_display_validates_schema_and_has_no_noon_gate() -> None:
    snapshot, slices, profile = _snapshot_and_slices(FIXTURES, CTX_AM)
    build = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=None,
        existing_tomorrow=None,
    )
    assert build.today.action == "created"
    assert build.tomorrow.action == "created"
    assert build.today.payload is not None
    assert build.tomorrow.payload is not None

    # tomorrow has status "ok" even at 08:30 (no 12:00 gate)
    assert build.tomorrow.payload["status"] == "ok"
    assert "upcoming_preview" not in build.today.payload
    assert build.tomorrow.payload["upcoming_preview"] == {
        "events_count": 0,
        "next_date": None,
        "horizon_to": None,
    }
    assert VALIDATOR.validate_own(DISPLAY_SCHEMA, build.today.payload) == []
    assert VALIDATOR.validate_own(DISPLAY_SCHEMA, build.tomorrow.payload) == []
    assert display_alert_keys(build) == []


def test_display_filters_terminal_states_orders_and_keeps_overnight_bounds() -> None:
    profile = _make_profile()
    addr_a = Address(
        street="вул. Миру",
        houses=("1", "2", "3"),
        houses_display="1-3",
        address_status="verified",
    )
    addr_b = Address(
        street="вул. Березнева",
        houses=("10",),
        houses_display="10",
        address_status="verified",
    )
    addr_c = Address(
        street="вул. Абрикосова",
        houses=("5",),
        houses_display="5",
        address_status="verified",
    )
    em_events = (
        _make_event(
            "em-city-overdue",
            kind="emergency",
            state="active",
            sid="UA68040390010084208",
            settlement="м. Старокостянтинів",
            unit_type="administrative_center",
            starts_at=datetime(2026, 12, 10, 19, 15, tzinfo=KYIV),
            ends_at=datetime(2026, 12, 11, 7, 30, tzinfo=KYIV),
            is_overdue=True,
            addresses=(addr_b, addr_a, addr_c),
            changes=({"at": "2026-12-10T22:00:00+02:00", "type": "added"},),
        ),
        _make_event(
            "em-restored",
            kind="emergency",
            state="restored",
            sid="UA68040390010084208",
            settlement="м. Старокостянтинів",
            unit_type="administrative_center",
            starts_at=datetime(2026, 12, 11, 5, 0, tzinfo=KYIV),
            ends_at=datetime(2026, 12, 11, 6, 0, tzinfo=KYIV),
            addresses=(addr_a,),
        ),
    )
    pl_events = (
        _make_event(
            "pl-samchyky",
            kind="planned",
            state="upcoming",
            sid="UA68040390150091945",
            settlement="с. Грибенинка",
            starts_at=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV),
            ends_at=datetime(2026, 12, 11, 17, 0, tzinfo=KYIV),
            addresses=(addr_a,),
            changes=({"at": "2026-12-11T08:00:00+02:00", "type": "time_changed"},),
        ),
        _make_event(
            "pl-baglai-z",
            kind="planned",
            state="active",
            sid="UA68040390240069418",
            settlement="с. Загірне",
            starts_at=datetime(2026, 12, 11, 8, 0, tzinfo=KYIV),
            ends_at=datetime(2026, 12, 11, 12, 0, tzinfo=KYIV),
            addresses=(addr_c,),
        ),
        _make_event(
            "pl-baglai-g",
            kind="planned",
            state="active",
            sid="UA68040390180015357",
            settlement="с. Губча",
            starts_at=datetime(2026, 12, 11, 8, 0, tzinfo=KYIV),
            ends_at=datetime(2026, 12, 11, 12, 0, tzinfo=KYIV),
            addresses=(addr_b,),
        ),
        _make_event(
            "pl-completed",
            kind="planned",
            state="completed",
            sid="UA68040390180015357",
            settlement="с. Губча",
            starts_at=datetime(2026, 12, 11, 1, 0, tzinfo=KYIV),
            ends_at=datetime(2026, 12, 11, 2, 0, tzinfo=KYIV),
            addresses=(addr_b,),
        ),
        _make_event(
            "pl-canceled",
            kind="planned",
            state="canceled",
            sid="UA68040390180015357",
            settlement="с. Губча",
            starts_at=datetime(2026, 12, 11, 14, 0, tzinfo=KYIV),
            ends_at=datetime(2026, 12, 11, 16, 0, tzinfo=KYIV),
            addresses=(addr_b,),
        ),
    )
    snapshot = SourceSnapshot(
        datasets={
            "emergency/today": _ok_result("emergency/today", "2026-12-11T08:20:00+02:00"),
            "planned/today": _ok_result("planned/today", "2026-12-11T08:25:00+02:00"),
            "emergency/tomorrow": _ok_result("emergency/tomorrow", "2026-12-11T08:20:00+02:00"),
            "planned/tomorrow": _ok_result("planned/tomorrow", "2026-12-11T08:25:00+02:00"),
        }
    )
    slices = {
        "emergency/today": AddressSlice(
            key="emergency/today", date="2026-12-11", status="ok", events=em_events
        ),
        "planned/today": AddressSlice(
            key="planned/today", date="2026-12-11", status="ok", events=pl_events
        ),
        "emergency/tomorrow": AddressSlice(
            key="emergency/tomorrow", date="2026-12-12", status="ok", events=()
        ),
        "planned/tomorrow": AddressSlice(
            key="planned/tomorrow", date="2026-12-12", status="ok", events=()
        ),
    }

    build = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=None,
        existing_tomorrow=None,
    )
    today = build.today.payload
    assert today is not None
    assert VALIDATOR.validate_own(DISPLAY_SCHEMA, today) == []

    # Terminal states filtered out completely.
    assert today["counts"] == {
        "total_events": 4,
        "emergency_active": 1,
        "planned_active": 2,
        "upcoming": 1,
        "completed": 0,
        "settlements": 4,
        "houses": 10,
    }
    assert today["last_change_at"] == "2026-12-11T08:00:00+02:00"

    # Section order: administrative_center -> okrugs sorted in Ukrainian.
    assert [s["unit_type"] for s in today["sections"]] == [
        "administrative_center",
        "starostynskyi_okrug",
        "starostynskyi_okrug",
    ]
    assert [s["name"] for s in today["sections"]] == [
        "м. Старокостянтинів",
        "Баглаївський старостинський округ",
        "Самчиківський старостинський округ",
    ]
    # Settlements inside okrug sorted in Ukrainian.
    baglai = today["sections"][1]["settlements"]
    assert [s["name"] for s in baglai] == ["с. Губча", "с. Загірне"]

    # Overnight bounds kept intact, overdue preserved, streets sorted by (-houses_count, name).
    city_ev = today["sections"][0]["settlements"][0]["events"][0]
    assert city_ev["starts_at"] == "2026-12-10T19:15:00+02:00"
    assert city_ev["ends_at"] == "2026-12-11T07:30:00+02:00"
    assert city_ev["is_overdue"] is True
    assert city_ev["resolved_at"] is None
    assert city_ev["last_change_type"] == "added"
    assert city_ev["streets"] == [
        {"name": "вул. Миру", "houses_count": 3, "partial": None, "total_houses": None},
        {"name": "вул. Абрикосова", "houses_count": 1, "partial": None, "total_houses": None},
        {"name": "вул. Березнева", "houses_count": 1, "partial": None, "total_houses": None},
    ]


def test_display_idempotent_when_only_timestamps_change(tmp_path: Path) -> None:
    feed_dir = tmp_path / "feed"
    snapshot, slices, profile = _snapshot_and_slices(FIXTURES, CTX_AM)
    first = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=None,
        existing_tomorrow=None,
    )
    write_display(feed_dir, first)
    today_bytes = (feed_dir / "data" / "display" / "today.json").read_bytes()
    tomorrow_bytes = (feed_dir / "data" / "display" / "tomorrow.json").read_bytes()

    second = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM_LATER,
        existing_today=read_existing_display(feed_dir, "today"),
        existing_tomorrow=read_existing_display(feed_dir, "tomorrow"),
    )
    assert second.today.action == "unchanged"
    assert second.tomorrow.action == "unchanged"
    assert second.today.payload_bytes is None
    assert second.tomorrow.payload_bytes is None
    assert (feed_dir / "data" / "display" / "today.json").read_bytes() == today_bytes
    assert (feed_dir / "data" / "display" / "tomorrow.json").read_bytes() == tomorrow_bytes


def test_display_fail_closed_per_slice_and_rollover_stale(tmp_path: Path) -> None:
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["datasets"]["emergency/today"]["sha256"] = "0" * 64
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    # 1. No existing files + invalid today -> today is error, tomorrow still created ok.
    snapshot, slices, profile = _snapshot_and_slices(root, CTX_AM)
    first = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=None,
        existing_tomorrow=None,
    )
    assert first.today.action == "created"
    assert first.today.payload is not None and first.today.payload["status"] == "error"
    assert first.today.payload["sections"] == []
    assert first.tomorrow.action == "created"
    assert first.tomorrow.payload is not None and first.tomorrow.payload["status"] == "ok"
    assert display_alert_keys(first) == [DISPLAY_TODAY_KEY]

    # 2. Same-date existing valid file + invalid today -> today frozen, existing kept.
    valid_snapshot, valid_slices, valid_profile = _snapshot_and_slices(FIXTURES, CTX_AM)
    valid = build_display(
        snapshot=valid_snapshot,
        address_slices=valid_slices,
        profile=valid_profile,
        ctx=CTX_AM,
        existing_today=None,
        existing_tomorrow=None,
    )
    frozen = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=valid.today.payload,
        existing_tomorrow=valid.tomorrow.payload,
    )
    assert frozen.today.action == "frozen"
    assert frozen.tomorrow.action == "unchanged"
    assert display_alert_keys(frozen) == [DISPLAY_TODAY_KEY]

    # 3. Cross-midnight existing file from yesterday + invalid today -> stale with empty sections.
    old_today = dict(valid.today.payload or {})
    old_today["date"] = "2026-12-10"
    stale = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=old_today,
        existing_tomorrow=valid.tomorrow.payload,
    )
    assert stale.today.action == "edited"
    assert stale.today.payload is not None and stale.today.payload["status"] == "stale"
    assert stale.today.payload["date"] == "2026-12-11"
    assert stale.today.payload["sections"] == []
    assert display_alert_keys(stale) == [DISPLAY_TODAY_KEY]


def test_display_waiting_slice_is_quiet(tmp_path: Path) -> None:
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    payload = json.loads((root / "synthetic-address-waiting.json").read_text(encoding="utf-8"))
    payload["slice"] = "tomorrow"
    payload["date"] = "2026-12-12"
    (root / "planned-tomorrow.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["datasets"]["planned/tomorrow"]["sha256"] = sha256_of_dataset(payload)
    manifest["datasets"]["planned/tomorrow"]["status"] = "waiting"
    manifest["datasets"]["planned/tomorrow"]["date"] = "2026-12-12"
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    snapshot, slices, profile = _snapshot_and_slices(root, CTX_AM)
    build = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=None,
        existing_tomorrow=None,
    )
    assert build.tomorrow.payload is not None
    assert build.tomorrow.payload["status"] == "waiting"
    assert VALIDATOR.validate_own(DISPLAY_SCHEMA, build.tomorrow.payload) == []
    assert display_alert_keys(build) == []


def test_runner_feed_only_and_dry_run_coexist_with_daily(tmp_path: Path, monkeypatch) -> None:
    from publisher import runner as runner_module

    monkeypatch.setattr(runner_module, "build_photo_desireds", lambda **kwargs: ([], []))
    monkeypatch.setattr(runner_module, "build_facebook_desireds", lambda **kwargs: ([], []))
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    feed_dir = tmp_path / "feed"

    dry = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="dry-run",
        state_store=store,
        write_state=False,
        feed_dir=feed_dir,
    )
    assert dry.display_actions == {"today": "created", "tomorrow": "created"}
    assert not (feed_dir / "data" / "display" / "today.json").exists()

    live = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        state_store=store,
        write_state=True,
        feed_dir=feed_dir,
    )
    assert live.feed_action == "created"
    assert live.display_actions == {"today": "created", "tomorrow": "created"}
    assert (feed_dir / "data" / "daily.json").exists()
    assert (feed_dir / "data" / "meta.json").exists()
    today = json.loads((feed_dir / "data" / "display" / "today.json").read_text(encoding="utf-8"))
    tomorrow = json.loads(
        (feed_dir / "data" / "display" / "tomorrow.json").read_text(encoding="utf-8")
    )
    assert VALIDATOR.validate_own(DISPLAY_SCHEMA, today) == []
    assert VALIDATOR.validate_own(DISPLAY_SCHEMA, tomorrow) == []


def test_runner_freezes_display_without_community_profile(tmp_path: Path) -> None:
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    (root / "community-profile.json").unlink()
    fetcher = FixtureFetcher(root)
    feed_dir = tmp_path / "feed"

    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        feed_dir=feed_dir,
    )
    assert run.display_actions == {"today": "frozen", "tomorrow": "frozen"}
    assert DISPLAY_TODAY_KEY in run.report["frozen_materials"]
    assert DISPLAY_TOMORROW_KEY in run.report["frozen_materials"]
    assert not (feed_dir / "data" / "display" / "today.json").exists()


def _sample_subqueue_tree(date_iso: str = "2026-12-11") -> dict:
    return {
        "schema_version": "1.0",
        "status": "ok",
        "community_id": "UA68040390000011141",
        "reference_version": date_iso,
        "source_sha256": "a" * 64,
        "generated_at": f"{date_iso}T06:00:00+02:00",
        "counts": {"settlements": 2, "streets": 7, "addresses": 9},
        "administrative_center": {
            "settlement_id": "UA68040390010084208",
            "settlement": "м. Старокостянтинів",
            "streets": {
                "вул. Миру": {
                    "street_id": "st-00000001",
                    "aliases": ["вулиця Миру"],
                    "houses": {"1": ["1.1"], "2": ["1.1"], "3": ["1.1"]},
                },
                "вул. Квітнева": {
                    "street_id": "st-00000002",
                    "aliases": [],
                    "houses": {"1": ["1.1"]},
                },
                "вул. Неповна": {
                    "street_id": "st-00000003",
                    "aliases": [],
                    "houses": {"1": ["1.1"], "2": ["1.1"], "3": ["1.1"], "4": ["1.1"]},
                },
                "вул. Неперевірена": {
                    "street_id": "st-00000004",
                    "aliases": [],
                    "houses": {"1": ["1.1"], "2": ["1.1"]},
                },
                "вул. Порожня": {
                    "street_id": "st-00000005",
                    "aliases": [],
                    "houses": {"1": ["1.1"], "2": ["1.1"]},
                },
            },
        },
        "starostynski_okruhy": [
            {
                "okrug_id": "samchyky",
                "settlements": [
                    {
                        "settlement_id": "UA68040390150091945",
                        "settlement": "с. Грибенинка",
                        "streets": {
                            "вул. Сковороди": {
                                "street_id": "st-00000006",
                                "aliases": [],
                                "houses": {str(i): ["2.1"] for i in range(1, 31)},
                            }
                        },
                    }
                ],
            }
        ],
    }


def test_display_marks_partial_and_full_streets_from_subqueue_tree() -> None:
    profile = _make_profile()
    tree = parse_subqueue_tree(_sample_subqueue_tree())
    addresses = (
        # Full residential coverage with an extra non-registry house -> partial: False.
        Address(
            street="вулиця Миру",  # matched via alias
            houses=("1", "2", "3", "3а"),
            houses_display="1-3, 3а",
            address_status="verified",
        ),
        # Single registered house covered -> partial: False.
        Address(
            street="вул. Квітнева",
            houses=("1",),
            houses_display="1",
            address_status="verified",
        ),
        # Partial coverage (3 of 4) -> partial: True.
        Address(
            street="вул. Неповна",
            houses=("1", "2", "3"),
            houses_display="1-3",
            address_status="verified",
        ),
        # Uncertain address_status -> partial: None even when subset.
        Address(
            street="вул. Неперевірена",
            houses=("1",),
            houses_display="1",
            address_status="unverified_street",
        ),
        # Empty houses list -> partial: None, total_houses preserved.
        Address(
            street="вул. Порожня",
            houses=(),
            houses_display="",
            address_status="verified",
        ),
        # Street not in subqueues/tree -> partial: None, total_houses: None.
        Address(
            street="вул. Невідома",
            houses=("7",),
            houses_display="7",
            address_status="verified",
        ),
    )
    snapshot = SourceSnapshot(
        datasets={
            "emergency/today": _ok_result("emergency/today", "2026-12-11T08:20:00+02:00"),
            "planned/today": _ok_result("planned/today", "2026-12-11T08:25:00+02:00"),
            "emergency/tomorrow": _ok_result("emergency/tomorrow", "2026-12-11T08:20:00+02:00"),
            "planned/tomorrow": _ok_result("planned/tomorrow", "2026-12-11T08:25:00+02:00"),
        }
    )
    slices = {
        "emergency/today": AddressSlice(
            key="emergency/today",
            date="2026-12-11",
            status="ok",
            events=(
                _make_event(
                    "em-city",
                    kind="emergency",
                    state="active",
                    sid="UA68040390010084208",
                    settlement="м. Старокостянтинів",
                    unit_type="administrative_center",
                    starts_at=datetime(2026, 12, 11, 8, 0, tzinfo=KYIV),
                    ends_at=datetime(2026, 12, 11, 12, 0, tzinfo=KYIV),
                    addresses=addresses,
                ),
            ),
        ),
        "planned/today": AddressSlice(
            key="planned/today",
            date="2026-12-11",
            status="ok",
            events=(
                _make_event(
                    "pl-village",
                    kind="planned",
                    state="upcoming",
                    sid="UA68040390150091945",
                    settlement="с. Грибенинка",
                    starts_at=datetime(2026, 12, 11, 9, 0, tzinfo=KYIV),
                    ends_at=datetime(2026, 12, 11, 17, 0, tzinfo=KYIV),
                    addresses=(
                        Address(
                            street="вул. Сковороди",
                            houses=("5",),
                            houses_display="5",
                            address_status="verified",
                        ),
                    ),
                ),
            ),
        ),
        "emergency/tomorrow": AddressSlice(
            key="emergency/tomorrow", date="2026-12-12", status="ok", events=()
        ),
        "planned/tomorrow": AddressSlice(
            key="planned/tomorrow", date="2026-12-12", status="ok", events=()
        ),
    }

    build = build_display(
        snapshot=snapshot,
        address_slices=slices,
        profile=profile,
        ctx=CTX_AM,
        existing_today=None,
        existing_tomorrow=None,
        subqueue_tree=tree,
    )
    today = build.today.payload
    assert today is not None
    assert VALIDATOR.validate_own(DISPLAY_SCHEMA, today) == []

    city_streets = {
        item["name"]: item
        for item in today["sections"][0]["settlements"][0]["events"][0]["streets"]
    }
    assert city_streets["вулиця Миру"] == {
        "name": "вулиця Миру",
        "houses_count": 4,
        "partial": False,
        "total_houses": 3,
    }
    assert city_streets["вул. Квітнева"] == {
        "name": "вул. Квітнева",
        "houses_count": 1,
        "partial": False,
        "total_houses": 1,
    }
    assert city_streets["вул. Неповна"] == {
        "name": "вул. Неповна",
        "houses_count": 3,
        "partial": True,
        "total_houses": 4,
    }
    assert city_streets["вул. Неперевірена"] == {
        "name": "вул. Неперевірена",
        "houses_count": 1,
        "partial": None,
        "total_houses": 2,
    }
    assert city_streets["вул. Порожня"] == {
        "name": "вул. Порожня",
        "houses_count": 0,
        "partial": None,
        "total_houses": 2,
    }
    assert city_streets["вул. Невідома"] == {
        "name": "вул. Невідома",
        "houses_count": 1,
        "partial": None,
        "total_houses": None,
    }

    village_street = today["sections"][1]["settlements"][0]["events"][0]["streets"][0]
    assert village_street == {
        "name": "вул. Сковороди",
        "houses_count": 1,
        "partial": True,
        "total_houses": 30,
    }


def test_runner_display_uses_subqueue_tree_and_degrades_gracefully(tmp_path: Path) -> None:
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    tree = {
        "schema_version": "1.0",
        "status": "ok",
        "community_id": "UA68040390000011141",
        "reference_version": "2026-12-11",
        "source_sha256": "b" * 64,
        "generated_at": "2026-12-11T06:00:00+02:00",
        "counts": {"settlements": 1, "streets": 1, "addresses": 1},
        "administrative_center": {
            "settlement_id": "UA68040390010084208",
            "settlement": "м. Старокостянтинів",
            "streets": {
                "вул. Квітнева": {
                    "street_id": "st-00000002",
                    "aliases": [],
                    "houses": {"1": ["1.1"]},
                }
            },
        },
        "starostynski_okruhy": [],
    }
    (root / "subqueues-tree.json").write_text(
        json.dumps(tree, ensure_ascii=False), encoding="utf-8"
    )
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["datasets"]["subqueues/tree"] = {
        "path": "data/subqueues/tree.json",
        "schema_version": "1.0",
        "sha256": sha256_of_dataset(tree),
        "generated_at": "2026-12-11T06:00:00+02:00",
        "date": None,
        "status": "ok",
    }
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    # 1. Valid subqueues/tree enriches street metadata.
    feed_ok = tmp_path / "feed-ok"
    fetcher = FixtureFetcher(root)
    run_ok = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        feed_dir=feed_ok,
    )
    assert run_ok.result == "ok"
    today_ok = json.loads((feed_ok / "data" / "display" / "today.json").read_text(encoding="utf-8"))
    all_streets = [
        st
        for sec in today_ok["sections"]
        for sl in sec["settlements"]
        for ev in sl["events"]
        for st in ev["streets"]
    ]
    kvitneva = next(st for st in all_streets if st["name"] == "вул. Квітнева")
    assert kvitneva["partial"] is False
    assert kvitneva["total_houses"] == 1

    # 2. Tampered SHA on subqueues/tree degrades gracefully without freezing display.
    manifest["datasets"]["subqueues/tree"]["sha256"] = "0" * 64
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    feed_bad = tmp_path / "feed-bad"
    run_bad = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX_AM,
        mode="feed-only",
        feed_dir=feed_bad,
    )
    assert run_bad.result == "ok"
    assert run_bad.display_actions == {"today": "created", "tomorrow": "created"}
    assert run_bad.report["frozen_materials"] == []
    today_bad = json.loads(
        (feed_bad / "data" / "display" / "today.json").read_text(encoding="utf-8")
    )
    all_streets_bad = [
        st
        for sec in today_bad["sections"]
        for sl in sec["settlements"]
        for ev in sl["events"]
        for st in ev["streets"]
    ]
    kvitneva_bad = next(st for st in all_streets_bad if st["name"] == "вул. Квітнева")
    assert kvitneva_bad["partial"] is None
    assert kvitneva_bad["total_houses"] is None
