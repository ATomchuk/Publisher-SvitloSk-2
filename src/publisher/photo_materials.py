"""Desired Telegram photo materials (TZ sections 4.1, 4.4, 5).

Covers and GPV pictures via the design renderers; the daily status card
last. A material's render timestamp is reused from state while its content
is unchanged, so images do not churn on every run.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from publisher.graphics.cover import render_cover
from publisher.graphics.design import DESIGN_DIR, GraphicsRefused, load_design
from publisher.graphics.gpv import render_gpv
from publisher.graphics.status_card import render_status_card
from publisher.model import AddressSlice, GpvSlice, Profile
from publisher.source import SourceSnapshot
from publisher.telegram_materials import (
    cover_caption,
    status_caption,
    status_state,
    summary_lines_for,
)
from publisher.timectx import KYIV, RunContext

RecordMap = dict[str, dict[str, Any]]

# The oblenergo publishes tomorrow's GPV only in the evening, so a
# ``waiting`` gpv/tomorrow before this hour is expected: the forecast set
# (cover + address posts) goes out without the GPV photo and that is not
# a freeze. From this hour on, a still-waiting tomorrow GPV is frozen.
GPV_TOMORROW_EXPECTED_HOUR = 20


@dataclass(frozen=True)
class DesiredPhoto:
    """One sendable photo post: image bytes plus caption and hashes."""

    material_key: str
    role: str
    target_date: str
    image_bytes: bytes
    sha256: str
    caption: str
    caption_sha256: str
    render_created_at: datetime
    design_version: str
    source_datasets: tuple[str, ...] = ()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _existing_created(record: dict[str, Any] | None) -> datetime | None:
    if not record:
        return None
    raw = record.get("render_created_at")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.strptime(raw, "%d.%m.%Y, %H:%M").replace(tzinfo=KYIV)
    except ValueError:
        return None


def _render_once(
    render_fn: Callable[[datetime], Image.Image],
    *,
    record: dict[str, Any] | None,
    ctx: RunContext,
) -> tuple[bytes, datetime]:
    """Render with the stored timestamp; re-render with run time only on change."""
    created = _existing_created(record) or ctx.now
    data = _png_bytes(render_fn(created))
    if record and record.get("content_hash") != _sha(data) and ctx.now != created:
        created = ctx.now
        data = _png_bytes(render_fn(created))
    return data, created


def _date_label(target: date) -> str:
    return target.strftime("%d.%m.%Y")


def build_photo_desireds(
    *,
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    gpv_slices: dict[str, GpvSlice],
    profile: Profile | None,
    ctx: RunContext,
    existing_records: RecordMap,
    design_dir: Path = DESIGN_DIR,
) -> tuple[list[DesiredPhoto], list[str]]:
    """Build desired photos in publication order; returns (desired, frozen_keys)."""
    design_version = str(load_design(design_dir).get("design_version", ""))
    desired: list[DesiredPhoto] = []
    frozen: list[str] = []

    def add(
        key: str,
        role: str,
        target: date,
        render_fn: Callable[[datetime], Image.Image],
        caption: str,
        sources: tuple[str, ...] = (),
    ) -> None:
        record = existing_records.get(key)
        try:
            data, created = _render_once(render_fn, record=record, ctx=ctx)
        except GraphicsRefused:
            frozen.append(key)
            return
        desired.append(
            DesiredPhoto(
                material_key=key,
                role=role,
                target_date=target.isoformat(),
                image_bytes=data,
                sha256=_sha(data),
                caption=caption,
                caption_sha256=_sha(caption.encode("utf-8")),
                render_created_at=created,
                design_version=design_version,
                source_datasets=sources,
            )
        )

    today = ctx.today
    tomorrow = ctx.tomorrow
    today_summary = summary_lines_for(
        {
            "emergency": address_slices.get("emergency/today"),
            "planned": address_slices.get("planned/today"),
        },
        profile,
    )
    add(
        f"telegram:cover:{today.isoformat()}",
        "cover",
        today,
        lambda _created: render_cover("today", today, design_dir=design_dir),
        cover_caption(today, is_forecast=False, summary_lines=today_summary),
    )
    _add_gpv(
        add, gpv_slices, "gpv/today", today, tomorrow=False, frozen=frozen, design_dir=design_dir
    )

    if ctx.now.hour >= 12:
        tomorrow_summary = summary_lines_for(
            {
                "emergency": address_slices.get("emergency/tomorrow"),
                "planned": address_slices.get("planned/tomorrow"),
            },
            profile,
        )
        add(
            f"telegram:forecast:cover:{tomorrow.isoformat()}",
            "cover",
            tomorrow,
            lambda _created: render_cover("tomorrow", tomorrow, design_dir=design_dir),
            cover_caption(tomorrow, is_forecast=True, summary_lines=tomorrow_summary),
        )
        gpv_tomorrow = snapshot.datasets.get("gpv/tomorrow")
        waiting_for_evening = (
            gpv_tomorrow is not None
            and gpv_tomorrow.status == "waiting"
            and ctx.now.hour < GPV_TOMORROW_EXPECTED_HOUR
        )
        if not waiting_for_evening:
            _add_gpv(
                add,
                gpv_slices,
                "gpv/tomorrow",
                tomorrow,
                tomorrow=True,
                frozen=frozen,
                design_dir=design_dir,
            )

    state_label, restrictions = status_state(snapshot, ctx)
    caption, _restrictions = status_caption(snapshot, ctx)
    add(
        f"telegram:monitor_status:{today.isoformat()}",
        "monitor_status",
        today,
        lambda created: render_status_card(
            state_label=state_label, restrictions=tuple(restrictions), created_at=created
        ),
        caption,
    )
    return desired, frozen


def _add_gpv(
    add: Callable[..., None],
    gpv_slices: dict[str, GpvSlice],
    slice_key: str,
    target: date,
    *,
    tomorrow: bool,
    frozen: list[str],
    design_dir: Path,
) -> None:
    key = (
        f"telegram:forecast:gpv:{target.isoformat()}"
        if tomorrow
        else f"telegram:gpv:{target.isoformat()}"
    )
    model = gpv_slices.get(slice_key)
    if model is None:
        frozen.append(key)
        return
    if tomorrow:
        caption = (
            f"Прогноз погодинних відключень на {_date_label(target)}. "
            "Попередні дані, можливі зміни."
        )
    else:
        caption = f"Графік погодинних відключень на {_date_label(target)}."
    add(
        key,
        "gpv",
        target,
        lambda created: render_gpv(
            model,
            created_at=created,
            design_dir=design_dir,
            variant="tomorrow" if tomorrow else "today",
        ),
        caption,
        sources=(slice_key,),
    )
