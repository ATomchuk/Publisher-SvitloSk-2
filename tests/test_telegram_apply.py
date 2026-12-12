"""Telegram apply tests with a fake client (TZ sections 4.1, 6.4)."""

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import requests

from publisher.runner import run_core
from publisher.source import FixtureFetcher, SourceClient
from publisher.state import FileStateStore, empty_state
from publisher.telegram_apply import apply_telegram_texts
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
    apply_telegram_texts(desired=[SUMMARY, CITY], state=state, client=client, ctx=CTX)
    outcome = apply_telegram_texts(desired=[SUMMARY], state=state, client=client, ctx=CTX)
    assert outcome.edited == 1
    last_edit_text = client.calls[-1][2]
    assert "знеструмлень немає" in last_edit_text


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
    assert client.calls and all(call[0] == "send" for call in client.calls)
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
