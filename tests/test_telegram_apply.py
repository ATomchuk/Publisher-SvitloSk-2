"""Telegram apply tests with a fake client (TZ sections 4.1, 6.4).

Traceability: INV-JRN-001, INV-STATE-001, INV-TEL-002, INV-TEL-003, INV-TEL-004,
REQ-STATE-004, REQ-STATE-005, REQ-TEL-003, REQ-TEL-004, REQ-TEL-005, REQ-TEL-006,
REQ-TEL-008, REQ-TEL-009
"""

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import requests

from publisher.canonical import sha256_of_dataset
from publisher.daylog import event_to_record
from publisher.model import (
    Address,
    Event,
    Territory,
    parse_address_slice,
    parse_gpv_slice,
    parse_profile,
)
from publisher.photo_materials import DesiredPhoto, build_photo_desireds
from publisher.runner import _purge_stale_forecasts, run_core
from publisher.source import FixtureFetcher, SourceClient
from publisher.state import FileStateStore, empty_state
from publisher.telegram_apply import (
    apply_telegram_photos,
    apply_telegram_texts,
    close_yesterday,
)
from publisher.telegram_client import (
    RealTelegramClient,
    TelegramApiError,
    TelegramUnknownOutcome,
)
from publisher.telegram_materials import DesiredMaterial, content_hash
from publisher.timectx import KYIV, RunContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CTX = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))
CITY_KEY = "telegram:city:2026-12-11:planned:UA68040390010084208:part1"


class FakeClient:
    """Records calls; can simulate definitive edit failure / unknown send."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.next_id = 100
        self.fail_edit = False
        self.unknown_send_marker: str | None = None
        self.unknown_photo = False

    def send_message(self, text: str) -> str:
        self.calls.append(("send", "", text))
        if self.unknown_send_marker and self.unknown_send_marker in text:
            raise TelegramUnknownOutcome("timeout on send")
        self.next_id += 1
        return str(self.next_id)

    def edit_message(self, remote_id: str, text: str) -> None:
        self.calls.append(("edit", remote_id, text))
        if self.fail_edit:
            raise TelegramApiError(400, "message can't be edited")

    def send_photo(self, photo_bytes: bytes, caption: str) -> str:
        self.calls.append(("send_photo", "", caption))
        if self.unknown_photo:
            raise TelegramUnknownOutcome("timeout on sendPhoto")
        self.next_id += 1
        return str(self.next_id)

    def edit_caption(self, remote_id: str, caption: str) -> None:
        self.calls.append(("edit_caption", remote_id, caption))

    def pin_message(self, remote_id: str) -> None:
        self.calls.append(("pin", remote_id, ""))

    def delete_message(self, remote_id: str) -> None:
        self.calls.append(("delete", remote_id, ""))


def _desired(key: str, text: str, role: str = "city") -> DesiredMaterial:
    return DesiredMaterial(
        material_key=key,
        role=role,
        target_date="2026-12-11",
        text=text,
        sha256=content_hash(text),
        part=1,
    )


SUMMARY = _desired("telegram:summary:2026-12-11:part1", "<b>Підсумок</b>", role="summary")
CITY = _desired(CITY_KEY, "<b>м. Старокостянтинів</b>\n- вул. Миру, буд. 1")


def test_create_then_repeat_is_noop() -> None:
    state = empty_state()
    client = FakeClient()
    first = apply_telegram_texts(desired=[SUMMARY, CITY], state=state, client=client, ctx=CTX)
    assert first.created == 2 and len(client.calls) == 2
    assert "Оновлено: 10:00" in client.calls[-1][2]
    second = apply_telegram_texts(desired=[SUMMARY, CITY], state=state, client=client, ctx=CTX)
    assert second.created == 0 and second.edited == 0 and second.skipped == 2
    assert len(client.calls) == 2


def test_edit_in_place_when_text_changes() -> None:
    state = empty_state()
    client = FakeClient()
    apply_telegram_texts(desired=[CITY], state=state, client=client, ctx=CTX)
    changed = _desired(CITY_KEY, "<b>м. Старокостянтинів</b>\n- вул. Миру, буд. 2")
    outcome = apply_telegram_texts(desired=[changed], state=state, client=client, ctx=CTX)
    assert outcome.edited == 1 and outcome.created == 0
    assert client.calls[-1][0] == "edit"


def test_edit_failure_creates_one_successor() -> None:
    state = empty_state()
    client = FakeClient()
    apply_telegram_texts(desired=[CITY], state=state, client=client, ctx=CTX)
    old_id = str(state["materials"][0]["remote_id"])
    client.fail_edit = True
    changed = _desired(CITY_KEY, "<b>м. Старокостянтинів</b>\n- вул. Миру, буд. 3")
    outcome = apply_telegram_texts(desired=[changed], state=state, client=client, ctx=CTX)
    assert outcome.edited == 1
    record = state["materials"][0]
    assert record["remote_id"] != old_id
    assert record["successor_id"] == record["remote_id"]
    assert old_id in record["previous_ids"]
    successor_text = [c for c in client.calls if c[0] == "send"][-1][2]
    assert successor_text.startswith("<b>ОНОВЛЕНО</b>")


def test_unknown_send_is_never_blindly_retried() -> None:
    state = empty_state()
    client = FakeClient()
    client.unknown_send_marker = "Миру"
    first = apply_telegram_texts(desired=[CITY], state=state, client=client, ctx=CTX)
    assert first.unknown == [CITY_KEY]
    assert state["materials"][0]["op_state"] == "unknown_outcome"
    calls_after_first = len(client.calls)
    second = apply_telegram_texts(desired=[CITY], state=state, client=client, ctx=CTX)
    assert second.unknown == [CITY_KEY]
    assert len(client.calls) == calls_after_first


def test_emptied_city_post_becomes_no_outages_text() -> None:
    state = empty_state()
    client = FakeClient()
    profile = _fixture_profile()
    apply_telegram_texts(
        desired=[SUMMARY, CITY], state=state, client=client, ctx=CTX, profile=profile
    )
    outcome = apply_telegram_texts(
        desired=[SUMMARY], state=state, client=client, ctx=CTX, profile=profile
    )
    assert outcome.edited == 1
    last_edit_text = client.calls[-1][2]
    assert "знеструмлень немає" in last_edit_text
    assert "м. Старокостянтинів" in last_edit_text


def test_emptied_city_post_without_profile_freezes() -> None:
    """No profile means no verified settlement title: freeze instead of guessing."""
    state = empty_state()
    client = FakeClient()
    apply_telegram_texts(desired=[SUMMARY, CITY], state=state, client=client, ctx=CTX)
    outcome = apply_telegram_texts(desired=[SUMMARY], state=state, client=client, ctx=CTX)
    assert outcome.frozen and outcome.edited == 0


CTX2 = RunContext.fix(now=datetime(2026, 12, 12, 0, 10, tzinfo=KYIV))


def test_close_yesterday_restores_full_text_and_freezes() -> None:
    state = empty_state()
    client = FakeClient()
    profile = _fixture_profile()
    apply_telegram_texts(
        desired=[SUMMARY, CITY], state=state, client=client, ctx=CTX, profile=profile
    )
    record = state["materials"][1]
    assert record["last_text"] == CITY.text
    # During the day the city outages end: post is shortened.
    apply_telegram_texts(desired=[SUMMARY], state=state, client=client, ctx=CTX, profile=profile)
    assert "знеструмлень немає" in client.calls[-1][2]
    assert record["last_text"] == CITY.text

    calls_before = len(client.calls)
    outcome = close_yesterday(state=state, client=client, ctx=CTX2)
    assert outcome.edited == 1 and outcome.frozen == []
    assert client.calls[-1][0] == "edit"
    assert client.calls[-1][2].startswith(CITY.text)
    assert record["op_state"] == "archived" and record["op_reason"] == "day closed"
    assert record["content_hash"] == content_hash(CITY.text)

    again = close_yesterday(state=state, client=client, ctx=CTX2)
    assert again.edited == 0
    assert len(client.calls) == calls_before + 1


def test_close_yesterday_dry_run_mutates_nothing_and_keeps_old_for_retention() -> None:
    import copy

    state = empty_state()
    client = FakeClient()
    profile = _fixture_profile()
    apply_telegram_texts(desired=[CITY], state=state, client=client, ctx=CTX, profile=profile)
    apply_telegram_texts(desired=[SUMMARY], state=state, client=client, ctx=CTX, profile=profile)
    state["materials"].append(
        {
            "material_key": "telegram:city:2026-12-10:planned:X:part1",
            "channel": "telegram",
            "role": "city",
            "target_date": "2026-12-10",
            "remote_id": "9",
            "content_hash": "0" * 64,
            "op_state": "active",
        }
    )
    before = copy.deepcopy(state)
    calls_before = len(client.calls)
    planned = close_yesterday(state=state, client=client, ctx=CTX2, dry_run=True)
    assert planned.edited == 1
    assert state == before
    assert len(client.calls) == calls_before

    real = close_yesterday(state=state, client=client, ctx=CTX2)
    assert real.edited == 1
    # ADR-0006: the rollover only touches yesterday; the 35-day retention pass
    # is what eventually removes older text records.
    old = next(m for m in state["materials"] if m.get("target_date") == "2026-12-10")
    assert old["material_key"] == "telegram:city:2026-12-10:planned:X:part1"

    from publisher.history import apply_retention

    ctx_after_window = RunContext.fix(now=datetime(2027, 1, 15, 0, 5, tzinfo=KYIV))
    removed = apply_retention(state, ctx=ctx_after_window)
    assert removed["materials"] == 1
    assert all(m.get("target_date") != "2026-12-10" for m in state["materials"])


def test_close_yesterday_archives_empty_day_materials() -> None:
    """REQ-STATE-005: an empty day covered by the log still closes cleanly."""
    state = empty_state()
    state["day_log_started_at"] = "2026-12-09T00:05:00+02:00"
    state["materials"] = [
        {
            "material_key": "telegram:cover:2026-12-10",
            "channel": "telegram",
            "target_date": "2026-12-10",
            "role": "cover",
            "remote_id": "700",
            "content_hash": "0" * 64,
            "caption_hash": "0" * 64,
            "op_state": "active",
        },
        {
            "material_key": "telegram:gpv:2026-12-10",
            "channel": "telegram",
            "target_date": "2026-12-10",
            "role": "gpv",
            "remote_id": "701",
            "content_hash": "0" * 64,
            "op_state": "active",
        },
    ]
    client = FakeClient()
    ctx_after_midnight = RunContext.fix(now=datetime(2026, 12, 11, 0, 10, tzinfo=KYIV))
    outcome = close_yesterday(state=state, client=client, ctx=ctx_after_midnight)
    cover = next(m for m in state["materials"] if m["material_key"] == "telegram:cover:2026-12-10")
    gpv = next(m for m in state["materials"] if m["material_key"] == "telegram:gpv:2026-12-10")
    assert cover["op_state"] == "archived" and cover["op_reason"] == "day closed"
    assert gpv["op_state"] == "archived" and gpv["op_reason"] == "day closed"
    caption_edits = [call for call in client.calls if call[0] == "edit_caption"]
    assert caption_edits and "Планові:" in caption_edits[-1][2]
    assert "Аварійні:" in caption_edits[-1][2]
    assert outcome.frozen == [] and outcome.unknown == []
    assert outcome.edited == 1


def test_runner_rollover_closes_yesterday(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    day11_client = FakeClient()
    run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=day11_client,
    )
    # Shorten today's city post (outages ended), as a later run would do.
    state = store.read()
    apply_telegram_texts(desired=[SUMMARY], state=state, client=day11_client, ctx=CTX)
    store.write(state)

    day12_client = FakeClient()
    run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX2,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=day12_client,
    )
    final_state = store.read()
    assert final_state["last_rotation_date"] == "2026-12-12"
    city_records = [
        m
        for m in final_state["materials"]
        if m.get("material_key", "").startswith("telegram:city:2026-12-11:")
    ]
    assert city_records and all(m.get("op_reason") == "day closed" for m in city_records)
    assert any(call[0] == "edit" and "Миру" in call[2] for call in day12_client.calls)


def test_merged_summary_post_is_deleted() -> None:
    state = empty_state()
    client = FakeClient()
    apply_telegram_texts(desired=[SUMMARY], state=state, client=client, ctx=CTX)
    assert len(state["materials"]) == 1
    client.calls.clear()
    outcome = apply_telegram_texts(
        desired=[], state=state, client=client, ctx=CTX, summary_merged=True
    )
    assert outcome.deleted == 1
    assert client.calls[0][0] == "delete"
    assert state["materials"] == []


def test_runner_rebuild_forecast_recreates_block(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    ctx_pm = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    first_client = FakeClient()
    run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=ctx_pm,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=first_client,
    )
    before = store.read()
    tomorrow_before = {
        m["material_key"]: m.get("remote_id")
        for m in before["materials"]
        if m.get("target_date") == "2026-12-12"
    }
    assert tomorrow_before  # forecast cover at least

    second_client = FakeClient()
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=ctx_pm,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=second_client,
        rebuild_forecast=True,
    )
    assert run.result == "ok"
    assert any(c[0] == "delete" for c in second_client.calls)
    forecast_cover = [c for c in second_client.calls if c[0] == "send_photo" and "ПРОГНОЗ" in c[2]]
    assert forecast_cover
    assert forecast_cover[0][2].startswith("Журнал знеструмлень на 12.12.2026 ПРОГНОЗ\n")
    assert not any(c[2].startswith("<b>ОНОВЛЕНО</b>") for c in second_client.calls)
    after = store.read()
    tomorrow_after = {
        m["material_key"]: m.get("remote_id")
        for m in after["materials"]
        if m.get("target_date") == "2026-12-12"
    }
    for key, old_remote in tomorrow_before.items():
        if key in tomorrow_after:
            assert tomorrow_after[key] != old_remote


def test_runner_rebuild_day_recreates_set_in_order(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    first_client = FakeClient()
    run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=first_client,
    )
    before = store.read()
    cover_before = next(
        m for m in before["materials"] if m.get("material_key") == "telegram:cover:2026-12-11"
    )

    second_client = FakeClient()
    second_client.next_id = 500
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=second_client,
        rebuild_day=True,
    )
    assert run.result == "ok"
    assert any(c[0] == "delete" for c in second_client.calls)
    photo_captions = [c[2] for c in second_client.calls if c[0] == "send_photo"]
    assert photo_captions[0].startswith("Журнал знеструмлень на 11.12.2026.")
    assert photo_captions[-1].startswith("QR-код веде у вебзастосунок SvitloSk.")
    assert not any(c[2].startswith("<b>ОНОВЛЕНО</b>") for c in second_client.calls)
    after = store.read()
    cover_after = next(
        m for m in after["materials"] if m.get("material_key") == "telegram:cover:2026-12-11"
    )
    assert cover_after["remote_id"] != cover_before["remote_id"]


def test_is_misordered_unit() -> None:
    from publisher.runner import _is_misordered

    state_ok = {
        "materials": [
            {"material_key": "a", "remote_id": "10"},
            {"material_key": "b", "remote_id": "20"},
        ]
    }
    state_bad = {
        "materials": [
            {"material_key": "a", "remote_id": "20"},
            {"material_key": "b", "remote_id": "10"},
        ]
    }
    assert not _is_misordered(state_ok, ["a", "b"])
    assert _is_misordered(state_bad, ["a", "b"])
    assert _is_misordered(state_bad, ["a", "missing", "b"])


def test_runner_auto_rebuilds_when_order_broken(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    first_client = FakeClient()
    run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=first_client,
    )
    # Simulate a cover replacement later in the day (moved to the end).
    state = store.read()
    for record in state["materials"]:
        if record.get("material_key") == "telegram:cover:2026-12-11":
            record["remote_id"] = "9999"
    store.write(state)

    second_client = FakeClient()
    second_client.next_id = 500
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=second_client,
    )
    assert run.result == "ok"
    assert any(c[0] == "delete" for c in second_client.calls)
    after = store.read()
    by_key = {m["material_key"]: m for m in after["materials"]}
    cover = by_key["telegram:cover:2026-12-11"]
    assert int(cover["remote_id"]) < int(by_key["telegram:monitor_status:2026-12-11"]["remote_id"])

    third_client = FakeClient()
    third_client.next_id = 900
    run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=third_client,
    )
    assert not any(c[0] == "delete" for c in third_client.calls)


def test_runner_dry_run_plans_without_calls_or_state() -> None:
    fetcher = FixtureFetcher(FIXTURES)
    client = FakeClient()
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="dry-run",
        telegram_client=client,
    )
    assert run.result == "ok"
    assert client.calls == []
    assert run.telegram_outcome is not None and run.telegram_outcome.created > 0


def test_runner_report_lists_missing_tomorrow_gpv_as_frozen(tmp_path: Path) -> None:
    """Regression: graphics freezes must reach the report's frozen_materials.

    A missing gpv/tomorrow slice after noon freezes the forecast photo;
    apply_once must propagate build_photo_desireds' frozen list to the
    outer run scope (nonlocal), otherwise the report stays silent.
    """
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    (root / "gpv-tomorrow.json").unlink()
    fetcher = FixtureFetcher(root)
    ctx_pm = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    run = run_core(source=SourceClient(fetcher, fetcher), ctx=ctx_pm, mode="dry-run")
    assert "telegram:forecast:gpv:2026-12-12" in run.report["frozen_materials"]


def _fixtures_with_waiting_tomorrow_gpv(tmp_path: Path) -> Path:
    root = tmp_path / "fixtures-waiting"
    shutil.copytree(FIXTURES, root)
    payload = json.loads((root / "synthetic-gpv-waiting.json").read_text(encoding="utf-8"))
    payload["slice"] = "tomorrow"
    payload["date"] = "2026-12-12"
    (root / "gpv-tomorrow.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["datasets"]["gpv/tomorrow"]["sha256"] = sha256_of_dataset(payload)
    manifest["datasets"]["gpv/tomorrow"]["status"] = "waiting"
    manifest["datasets"]["gpv/tomorrow"]["date"] = "2026-12-12"
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return root


def test_waiting_tomorrow_gpv_before_evening_is_not_frozen(tmp_path: Path) -> None:
    """Tomorrow GPV appears only in the evening: daytime waiting is expected.

    Before the evening threshold the forecast set goes out without the
    GPV photo and the report must not list it as frozen (no alert).
    """
    root = _fixtures_with_waiting_tomorrow_gpv(tmp_path)
    fetcher = FixtureFetcher(root)
    ctx_day = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    run = run_core(source=SourceClient(fetcher, fetcher), ctx=ctx_day, mode="dry-run")
    assert "telegram:forecast:gpv:2026-12-12" not in run.report["frozen_materials"]
    assert run.telegram_outcome is not None
    assert "telegram:forecast:gpv:2026-12-12" not in run.telegram_outcome.created_keys


def test_waiting_tomorrow_gpv_after_evening_is_frozen(tmp_path: Path) -> None:
    """After the evening threshold a still-waiting tomorrow GPV is a freeze."""
    root = _fixtures_with_waiting_tomorrow_gpv(tmp_path)
    fetcher = FixtureFetcher(root)
    ctx_eve = RunContext.fix(now=datetime(2026, 12, 11, 21, 0, tzinfo=KYIV))
    run = run_core(source=SourceClient(fetcher, fetcher), ctx=ctx_eve, mode="dry-run")
    assert "telegram:forecast:gpv:2026-12-12" in run.report["frozen_materials"]


def test_runner_full_publishes_texts_once(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    client = FakeClient()
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=client,
    )
    assert run.result == "ok"
    ops = [call[0] for call in client.calls]
    assert ops[0] == "send_photo"  # cover is the first post of the day
    assert "send" in ops and "send_photo" in ops  # texts and photos published
    photo_captions = [call[2] for call in client.calls if call[0] == "send_photo"]
    assert photo_captions[0].startswith("Журнал знеструмлень на 11.12.2026.")
    assert "Старокостянтинівська громада" not in photo_captions[0]
    assert "Планові:</b>" in photo_captions[0] and "Аварійні:</b>" in photo_captions[0]
    assert not any(
        c[2].startswith("<b>Планові знеструмлення:</b>") for c in client.calls if c[0] == "send"
    )
    assert photo_captions[1].startswith("Графік погодинних відключень на 11.12.2026")
    assert photo_captions[-1].startswith("QR-код веде у вебзастосунок SvitloSk.")
    # Owner decision 2026-12-17: the GPV chart follows the day cover (the cover
    # carries today's outage list), so no text post may come between them.
    gpv_index = ops.index("send_photo", 1)
    assert ops[:gpv_index] == ["send_photo"]
    assert "send" in ops[gpv_index + 1 :]  # city/okrug details follow the chart
    assert not any(c[0] == "pin" for c in client.calls)
    assert store.path.exists()

    repeat_client = FakeClient()
    repeat = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=repeat_client,
    )
    assert repeat.telegram_outcome is not None
    assert repeat.telegram_outcome.created == 0 and repeat.telegram_outcome.edited == 0
    assert repeat_client.calls == []


def test_runner_gpv_follows_cover_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The GPV chart goes right after the cover block (owner decision 2026-12-17).

    When the day summary does not fit the cover caption it becomes a separate
    post, which still belongs to the cover block: order is cover → summary →
    ГПВ → city/okrug details.
    """
    from publisher import telegram_materials

    monkeypatch.setattr(telegram_materials, "summary_fits_caption", lambda *a, **k: False)
    fetcher = FixtureFetcher(FIXTURES)
    store = FileStateStore(tmp_path / "state.json")
    client = FakeClient()
    run = run_core(
        source=SourceClient(fetcher, fetcher),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=client,
    )
    assert run.result == "ok"
    ops = [call[0] for call in client.calls]
    assert ops[:3] == ["send_photo", "send", "send_photo"]
    photo_captions = [call[2] for call in client.calls if call[0] == "send_photo"]
    assert photo_captions[0].startswith("Журнал знеструмлень на 11.12.2026.")
    assert photo_captions[1].startswith("Графік погодинних відключень на 11.12.2026")
    assert "send" in ops[3:]  # details follow the chart
    state = store.read()
    keys = [m["material_key"] for m in state["materials"]]
    assert any(k.startswith("telegram:summary:2026-12-11") for k in keys)


class _Response:
    def __init__(self, body: dict[str, Any], status_code: int = 200) -> None:
        self._body = body
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._body

    def raise_for_status(self) -> None:
        return None


class _Session:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = responses
        self.posts: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> Any:
        self.posts.append({"url": url, **kwargs})
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_real_client_retries_edit_after_429() -> None:
    session = _Session(
        [
            _Response(
                {
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests",
                    "parameters": {"retry_after": 7},
                }
            ),
            _Response({"ok": True, "result": True}),
        ]
    )
    sleeps: list[float] = []
    client = RealTelegramClient(
        "TOKEN", "123", session=session, min_interval_s=0, sleeper=sleeps.append
    )  # type: ignore[arg-type]
    client.edit_message("5", "text")
    assert 7.0 in sleeps
    assert session.posts[0]["json"]["parse_mode"] == "HTML"


def test_real_client_send_timeout_is_unknown_outcome() -> None:
    session = _Session([requests.Timeout("slow")])
    client = RealTelegramClient(
        "TOKEN", "123", session=session, min_interval_s=0, sleeper=lambda _s: None
    )  # type: ignore[arg-type]
    with pytest.raises(TelegramUnknownOutcome):
        client.send_message("text")
    assert len(session.posts) == 1


def test_real_client_retries_send_after_429() -> None:
    """429 means the post was not created, so waiting retry_after and resending is safe."""
    session = _Session(
        [
            _Response(
                {
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests: retry after 7",
                    "parameters": {"retry_after": 7},
                }
            ),
            _Response({"ok": True, "result": {"message_id": 42}}),
        ]
    )
    sleeps: list[float] = []
    client = RealTelegramClient(
        "TOKEN", "123", session=session, min_interval_s=0, sleeper=sleeps.append
    )  # type: ignore[arg-type]
    assert client.send_message("text") == "42"
    assert 7.0 in sleeps
    assert len(session.posts) == 2


def test_real_client_retries_photo_send_after_429() -> None:
    session = _Session(
        [
            _Response(
                {
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests: retry after 5",
                    "parameters": {"retry_after": 5},
                }
            ),
            _Response({"ok": True, "result": {"message_id": 43}}),
        ]
    )
    sleeps: list[float] = []
    client = RealTelegramClient(
        "TOKEN", "123", session=session, min_interval_s=0, sleeper=sleeps.append
    )  # type: ignore[arg-type]
    assert client.send_photo(b"png", "caption") == "43"
    assert 5.0 in sleeps
    assert len(session.posts) == 2


def test_real_client_send_does_not_retry_definite_errors() -> None:
    session = _Session(
        [
            _Response(
                {
                    "ok": False,
                    "error_code": 400,
                    "description": "Bad Request: message is too long",
                }
            ),
        ]
    )
    sleeps: list[float] = []
    client = RealTelegramClient(
        "TOKEN", "123", session=session, min_interval_s=0, sleeper=sleeps.append
    )  # type: ignore[arg-type]
    with pytest.raises(TelegramApiError):
        client.send_message("text")
    assert sleeps == []
    assert len(session.posts) == 1


def _photo(key: str, data: bytes, caption: str, role: str = "gpv") -> DesiredPhoto:
    import hashlib

    return DesiredPhoto(
        material_key=key,
        role=role,
        target_date="2026-12-11",
        image_bytes=data,
        sha256=hashlib.sha256(data).hexdigest(),
        caption=caption,
        caption_sha256=hashlib.sha256(caption.encode()).hexdigest(),
        render_created_at=CTX.now,
        design_version="1.3",
    )


def test_photo_caption_edit_then_image_replace() -> None:
    state = empty_state()
    client = FakeClient()
    gpv_key = "telegram:gpv:2026-12-11"
    first = _photo(gpv_key, b"img-v1", "caption v1")
    apply_telegram_photos(desired=[first], state=state, client=client, ctx=CTX)
    assert [c[0] for c in client.calls] == ["send_photo"]
    record = state["materials"][0]
    assert record["design_version"] == "1.3" and record["caption_hash"]

    client.calls.clear()
    caption_only = _photo(gpv_key, b"img-v1", "caption v2")
    outcome = apply_telegram_photos(desired=[caption_only], state=state, client=client, ctx=CTX)
    assert outcome.edited == 1 and [c[0] for c in client.calls] == ["edit_caption"]

    client.calls.clear()
    replaced = _photo(gpv_key, b"img-v2", "caption v2")
    outcome = apply_telegram_photos(desired=[replaced], state=state, client=client, ctx=CTX)
    assert outcome.created == 1 and outcome.deleted == 1
    assert [c[0] for c in client.calls] == ["send_photo", "delete"]


def test_photo_unknown_outcome_not_retried() -> None:
    state = empty_state()
    client = FakeClient()
    client.unknown_photo = True
    item = _photo("telegram:cover:2026-12-11", b"img", "cap", role="cover")
    first = apply_telegram_photos(desired=[item], state=state, client=client, ctx=CTX)
    assert first.unknown == [item.material_key]
    assert state["materials"][0]["op_state"] == "unknown_outcome"
    calls_after = len(client.calls)
    second = apply_telegram_photos(desired=[item], state=state, client=client, ctx=CTX)
    assert second.unknown == [item.material_key]
    assert len(client.calls) == calls_after


def test_status_recreated_to_end_and_deleted_at_rollover() -> None:
    state = empty_state()
    client = FakeClient()
    status = _photo(
        "telegram:monitor_status:2026-12-11", b"status-img", "cap", role="monitor_status"
    )
    apply_telegram_photos(desired=[status], state=state, client=client, ctx=CTX)
    record = state["materials"][0]
    assert record.get("op_reason") != "pinned"
    old_remote = record["remote_id"]

    client.calls.clear()
    moved = apply_telegram_photos(
        desired=[status], state=state, client=client, ctx=CTX, move_status_to_end=True
    )
    assert moved.created == 1 and moved.deleted == 1
    assert [c[0] for c in client.calls] == ["send_photo", "delete"]
    assert record["remote_id"] != old_remote

    client.calls.clear()
    closing = close_yesterday(state=state, client=client, ctx=CTX2)
    assert closing.deleted == 1
    assert [c[0] for c in client.calls] == ["delete"]
    assert all(m.get("material_key") != status.material_key for m in state["materials"])


def test_forecast_materials_use_namespaced_keys() -> None:
    """ADR-0002: the forecast set lives in its own key space, never in day keys."""
    fetcher = FixtureFetcher(FIXTURES)
    ctx_pm = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    snapshot = SourceClient(fetcher, fetcher).collect(ctx_pm)
    address_slices = {
        key: parse_address_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if item.integrity_ok and item.payload is not None and not key.startswith("gpv/")
    }
    gpv_slices = {
        key: parse_gpv_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if key.startswith("gpv/") and item.integrity_ok and item.payload is not None
    }
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    photos, _frozen = build_photo_desireds(
        snapshot=snapshot,
        address_slices=address_slices,
        gpv_slices=gpv_slices,
        profile=profile,
        ctx=ctx_pm,
        existing_records={},
    )
    photo_keys = {photo.material_key for photo in photos}
    assert "telegram:forecast:cover:2026-12-12" in photo_keys
    # gpv/tomorrow is waiting in the fixtures before the evening threshold, so
    # the forecast carousel photo is absent; its key is covered by the generic
    # prefix assertion below when it does appear.
    assert "telegram:cover:2026-12-11" in photo_keys
    assert "telegram:gpv:2026-12-11" in photo_keys
    for photo in photos:
        if photo.role not in {"cover", "gpv"}:
            continue
        if photo.target_date == "2026-12-12":
            assert photo.material_key.startswith("telegram:forecast:")
        else:
            assert photo.material_key.startswith(
                "telegram:cover:"
            ) or photo.material_key.startswith("telegram:gpv:")


def test_rotation_purges_legacy_forecast_materials(tmp_path: Path) -> None:
    """ADR-0002: yesterday's forecast records are deleted, not reused as today's set."""
    store = FileStateStore(tmp_path / "state.json")
    state = empty_state()
    state["last_rotation_date"] = "2026-12-10"
    legacy = {
        "telegram:cover:2026-12-11": ("cover", "9001"),
        "telegram:gpv:2026-12-11": ("gpv", "9002"),
        "telegram:city:2026-12-11:planned:UA68040390010084208:part1": ("city", "9003"),
    }
    state["materials"] = [
        {
            "material_key": key,
            "channel": "telegram",
            "target_date": "2026-12-11",
            "role": role,
            "remote_id": remote,
            "content_hash": "0" * 64,
            "op_state": "active",
        }
        for key, (role, remote) in legacy.items()
    ]
    store.write(state)
    client = FakeClient()
    run = run_core(
        source=SourceClient(FixtureFetcher(FIXTURES), FixtureFetcher(FIXTURES)),
        ctx=CTX,
        mode="full",
        state_store=store,
        write_state=True,
        telegram_client=client,
    )
    assert run.result == "ok"
    deleted_ids = {call[1] for call in client.calls if call[0] == "delete"}
    assert {"9001", "9002", "9003"} <= deleted_ids
    after = store.read()
    assert after["last_rotation_date"] == "2026-12-11"
    surviving_ids = {str(m.get("remote_id")) for m in after["materials"]}
    assert not ({"9001", "9002", "9003"} & surviving_ids)


class _FakeFacebookDeleter:
    """Minimal Facebook client surface for purge tests."""

    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete_post(self, post_id: str) -> None:
        self.deleted.append(post_id)


def test_stale_forecast_records_are_deleted_on_any_pass() -> None:
    """ADR-0002: a forecast post for a day that is over never stays on the page."""
    state = empty_state()
    state["materials"] = [
        {
            "material_key": "telegram:forecast:cover:2026-12-10",
            "channel": "telegram",
            "target_date": "2026-12-10",
            "role": "cover",
            "remote_id": "9010",
            "content_hash": "0" * 64,
            "op_state": "active",
        },
        {
            "material_key": "facebook:forecast_post:2026-12-10",
            "channel": "facebook",
            "target_date": "2026-12-10",
            "role": "cover",
            "remote_id": "9020",
            "content_hash": "0" * 64,
            "op_state": "active",
        },
        {
            "material_key": "telegram:cover:2026-12-11",
            "channel": "telegram",
            "target_date": "2026-12-11",
            "role": "cover",
            "remote_id": "9030",
            "content_hash": "0" * 64,
            "op_state": "active",
        },
    ]
    telegram = FakeClient()
    facebook = _FakeFacebookDeleter()
    outcome, facebook_deleted = _purge_stale_forecasts(
        state,
        ctx=CTX,
        telegram_client=telegram,
        facebook_client=facebook,  # type: ignore[arg-type]
        dry_run=False,
    )
    assert outcome.deleted == 1
    assert facebook_deleted == 1
    assert facebook.deleted == ["9020"]
    assert [call[1] for call in telegram.calls] == ["9010"]
    keys = {str(m.get("material_key")) for m in state["materials"]}
    assert keys == {"telegram:cover:2026-12-11"}


def _fixture_profile():
    import json

    payload = json.loads((FIXTURES / "community-profile.json").read_text(encoding="utf-8"))
    return parse_profile(payload)


def _logged_event(
    uid: str, *, kind: str = "emergency", state: str = "completed", street: str = "вул. Миру"
) -> dict:
    event = Event(
        event_uid=uid,
        event_id=uid,
        kind=kind,
        state=state,
        is_overdue=False,
        starts_at=datetime(2026, 12, 10, 3, 25, tzinfo=KYIV),
        ends_at=datetime(2026, 12, 10, 4, 25, tzinfo=KYIV),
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


def test_finalize_day_builds_full_history_from_day_log() -> None:
    """ADR-0003: a closed day is rebuilt from the log, not from the last slice."""
    state = empty_state()
    state["day_log"] = [
        {
            "date": "2026-12-10",
            "category": "emergency",
            "event_uid": "em-a",
            "event": _logged_event("em-a", street="вул. Миру"),
            "first_seen_at": "2026-12-10T09:00:00+02:00",
            "last_seen_at": "2026-12-10T20:00:00+02:00",
        },
        {
            "date": "2026-12-10",
            "category": "planned",
            "event_uid": "pl-b",
            "event": _logged_event("pl-b", kind="planned", state="restored", street="вул. Лісова"),
            "first_seen_at": "2026-12-10T09:00:00+02:00",
            "last_seen_at": "2026-12-10T18:00:00+02:00",
        },
    ]
    state["day_log_started_at"] = "2026-12-09T00:05:00+02:00"
    shortened = "Станом на 20:00 знеструмлень немає."
    state["materials"] = [
        {
            "material_key": "telegram:city:2026-12-10:emergency:UA68040390010084208:part1",
            "channel": "telegram",
            "target_date": "2026-12-10",
            "role": "city",
            "part": 1,
            "remote_id": "700",
            "content_hash": content_hash(shortened),
            "last_text": shortened,
            "op_state": "active",
        }
    ]
    client = FakeClient()
    ctx_after_midnight = RunContext.fix(now=datetime(2026, 12, 11, 0, 10, tzinfo=KYIV))
    outcome = close_yesterday(state=state, client=client, ctx=ctx_after_midnight)
    edited = [call for call in client.calls if call[0] == "edit"]
    assert edited and edited[-1][1] == "700"
    assert "вул. Миру" in edited[-1][2]
    assert "Оновлено: 00:10" in edited[-1][2]
    archived = [
        m
        for m in state["materials"]
        if m.get("material_key") == "telegram:city:2026-12-10:emergency:UA68040390010084208:part1"
    ][0]
    assert archived["op_state"] == "archived"
    # The planned city post had no live record: the complete history is created.
    planned = [
        m
        for m in state["materials"]
        if m.get("material_key") == "telegram:city:2026-12-10:planned:UA68040390010084208:part1"
    ]
    assert planned and planned[0]["op_state"] == "archived"
    assert outcome.created >= 1


def test_real_telegram_client_send_photo_disable_notification() -> None:
    captured: list[dict[str, Any]] = []

    class _FakeResp:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {"ok": True, "result": {"message_id": 555}}

    class _FakeSession:
        def post(self, url: str, **kwargs: Any) -> _FakeResp:
            captured.append({"url": url, "data": dict(kwargs.get("data") or {})})
            return _FakeResp()

    client = RealTelegramClient(
        "tok",
        "-1001",
        session=_FakeSession(),  # type: ignore[arg-type]
        min_interval_s=0.0,
    )
    assert client.send_photo(b"png", "cap1") == "555"
    assert "disable_notification" not in captured[0]["data"]
    assert client.send_photo(b"png", "cap2", disable_notification=True) == "555"
    assert captured[1]["data"]["disable_notification"] == "true"
