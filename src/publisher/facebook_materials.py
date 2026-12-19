"""Desired Facebook materials (TZ section 4.3): two text posts with
covers and two GPV carousel posts. No status post (owner decision
14.12.2026). Forecast materials only after 12:00 Europe/Kyiv; a
``waiting`` tomorrow GPV before the evening threshold is expected
and silently skipped, exactly as for Telegram photos.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from publisher.graphics.design import DESIGN_DIR, GraphicsRefused, load_design
from publisher.graphics.facebook_carousel import render_facebook_carousel
from publisher.graphics.facebook_cover import render_facebook_cover
from publisher.messages import msg
from publisher.model import AddressSlice, Event, GpvSlice, Profile
from publisher.photo_materials import GPV_TOMORROW_EXPECTED_HOUR
from publisher.source import SourceSnapshot
from publisher.telegram_materials import (
    MONTHS_GENITIVE_FALLBACK,
    MaterialDraft,
    build_history_drafts,
    build_telegram_drafts,
    history_slices,
    load_months_genitive,
    summary_lines_for,
)
from publisher.timectx import KYIV, RunContext

FACEBOOK_TEXT_LIMIT = 63206
_TAG_RE = re.compile(r"</?(?:b|blockquote)>")


@dataclass(frozen=True)
class _FacebookBlock:
    """One plain-text block of a Facebook day post.

    ``kind`` is ``title``, ``settlement`` or ``section``.  The metadata lets
    the splitter repeat the current territory/settlement context when a post
    has to be continued in a second Facebook post.
    """

    kind: str
    text: str
    title: str = ""
    settlement: str | None = None


@dataclass(frozen=True)
class DesiredFacebook:
    """One publishable Facebook post: message plus photo bytes."""

    material_key: str
    role: str
    target_date: date
    message: str
    images: tuple[bytes, ...]
    image_hashes: tuple[str, ...]
    content_hash: str
    source_datasets: tuple[str, ...]
    design_version: str
    part: int | None = None


def _content_hash(message: str, image_hashes: tuple[str, ...]) -> str:
    digest = hashlib.sha256()
    digest.update(message.encode("utf-8"))
    for image_hash in image_hashes:
        digest.update(b"\0")
        digest.update(image_hash.encode("ascii"))
    return digest.hexdigest()


def _image_hashes(images: list[Image.Image]) -> tuple[bytes, ...]:
    hashed: list[bytes] = []
    for image in images:
        import io

        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        hashed.append(buffer.getvalue())
    return tuple(hashed)


def _existing_created(record: dict[str, Any] | None, ctx: RunContext) -> datetime:
    if record:
        raw = record.get("render_created_at")
        if isinstance(raw, str):
            try:
                return datetime.strptime(raw, "%d.%m.%Y, %H:%M").replace(tzinfo=KYIV)
            except ValueError:
                pass
    return ctx.now


def _plain_text(
    target: date,
    *,
    is_forecast: bool,
    weekday: str,
    summary_lines: list[str],
    sections_text: str,
) -> str:
    """FB text-post opening (owner format 15.12.2026): journal title line
    with date and weekday, then the Планові/Аварійні summary lines."""
    forecast_suffix = msg("facebook.forecast_suffix") if is_forecast else ""
    header = msg(
        "facebook.header",
        date=f"{target:%d.%m.%Y}",
        weekday=weekday,
        forecast=forecast_suffix,
    )
    parts = [header, *summary_lines]
    text = "\n".join(parts)
    if sections_text:
        text += "\n\n" + sections_text
    if is_forecast:
        text += "\n\n" + msg("facebook.trailer")
    return text


def _strip_html(text: str) -> str:
    return html.unescape(_TAG_RE.sub("", text)).strip()


def _blocks_from_drafts(drafts: list[MaterialDraft], target: date) -> list[_FacebookBlock]:
    """Render city/okrug drafts as plain-text blocks, keeping split context."""
    blocks: list[_FacebookBlock] = []
    for draft in drafts:
        if draft.target_date != target.isoformat() or draft.role not in ("city", "okrug"):
            continue
        title = "\n".join(_strip_html(line) for line in draft.header_lines)
        if title:
            blocks.append(_FacebookBlock("title", title, title=title))
        settlement: str | None = None
        for section in draft.sections:
            if section.heading_only:
                settlement = _strip_html(section.heading)
                if settlement:
                    blocks.append(
                        _FacebookBlock(
                            "settlement",
                            settlement,
                            title=title,
                            settlement=settlement,
                        )
                    )
                continue
            block_lines: list[str] = []
            if section.heading:
                block_lines.append(_strip_html(section.heading))
            block_lines.extend(_strip_html(line) for line in section.lines)
            if section.emergency:
                # Mirror the Telegram <blockquote> rail: every line gets a bar.
                block_lines = [msg("facebook.emergency_rail", line=line) for line in block_lines]
            if block_lines:
                blocks.append(
                    _FacebookBlock(
                        "section",
                        "\n".join(block_lines),
                        title=title,
                        settlement=settlement,
                    )
                )
    return blocks


def _sections_text_from_drafts(drafts: list[MaterialDraft], target: date) -> str:
    """Render city/okrug drafts as one plain-text body (no Telegram markers)."""
    return "\n\n".join(block.text for block in _blocks_from_drafts(drafts, target))


def _context_blocks(block: _FacebookBlock) -> list[_FacebookBlock]:
    """Context repeated when a continuation starts in the middle of a draft."""
    if block.kind == "title" or not block.title:
        return []
    context = [_FacebookBlock("title", block.title, title=block.title)]
    if block.kind == "section" and block.settlement:
        context.append(
            _FacebookBlock(
                "settlement",
                block.settlement,
                title=block.title,
                settlement=block.settlement,
            )
        )
    return context


def _render_facebook_blocks(
    blocks: list[_FacebookBlock],
    *,
    header: str,
    summary_lines: list[str],
    trailer: str,
    index: int,
    total: int,
    include_trailer: bool,
) -> str:
    lines = [header]
    if index == 1:
        lines.extend(summary_lines)
    if total > 1:
        lines.append(msg("facebook.continuation", index=index, total=total))
    text = "\n".join(lines)
    if blocks:
        text += "\n\n" + "\n\n".join(block.text for block in blocks)
    if include_trailer and trailer:
        text += "\n\n" + trailer
    return text


def _split_facebook_blocks(
    blocks: list[_FacebookBlock],
    *,
    header: str,
    summary_lines: list[str],
    trailer: str,
) -> list[str] | None:
    """Split at block boundaries; repeat the running context on each part.

    Blocks are complete territory/settlement/section chunks.  The splitter
    never cuts an address line or a number.  A single section that cannot fit
    even with the repeated context returns ``None`` (the caller freezes it).
    """

    def fit(part_blocks: list[_FacebookBlock], *, is_first: bool) -> bool:
        # Reserve the longest continuation marker and the forecast trailer for
        # every part; actual rendered parts can only be shorter.
        text = _render_facebook_blocks(
            part_blocks,
            header=header,
            summary_lines=summary_lines,
            trailer=trailer,
            index=1 if is_first else 2,
            total=99,
            include_trailer=True,
        )
        return len(text) <= FACEBOOK_TEXT_LIMIT

    parts: list[list[_FacebookBlock]] = []
    current: list[_FacebookBlock] = []
    for block in blocks:
        if current:
            candidate = [*current, block]
            if fit(candidate, is_first=not parts):
                current = candidate
                continue
            parts.append(current)
            current = []
        candidate = [*_context_blocks(block), block]
        if not fit(candidate, is_first=not parts):
            return None
        current = candidate
    if current:
        parts.append(current)
    if len(parts) <= 1:
        return None
    total = len(parts)
    messages = [
        _render_facebook_blocks(
            part,
            header=header,
            summary_lines=summary_lines,
            trailer=trailer,
            index=index,
            total=total,
            include_trailer=index == total,
        )
        for index, part in enumerate(parts, start=1)
    ]
    if any(len(message) > FACEBOOK_TEXT_LIMIT for message in messages):
        return None
    return messages


def _message_parts(
    blocks: list[_FacebookBlock],
    *,
    target: date,
    is_forecast: bool,
    weekday: str,
    summary_lines: list[str],
) -> list[str]:
    sections_text = "\n\n".join(block.text for block in blocks)
    full = _plain_text(
        target,
        is_forecast=is_forecast,
        weekday=weekday,
        summary_lines=summary_lines,
        sections_text=sections_text,
    )
    if len(full) <= FACEBOOK_TEXT_LIMIT:
        return [full]
    header = msg(
        "facebook.header",
        date=f"{target:%d.%m.%Y}",
        weekday=weekday,
        forecast=msg("facebook.forecast_suffix") if is_forecast else "",
    )
    trailer = msg("facebook.trailer") if is_forecast else ""
    return (
        _split_facebook_blocks(
            blocks,
            header=header,
            summary_lines=summary_lines,
            trailer=trailer,
        )
        or []
    )


def build_facebook_history_message(
    *,
    events: dict[str, list[Event]],
    profile: Profile | None,
    target: date,
    months: tuple[str, ...] | None = None,
    design_dir: Path = DESIGN_DIR,
) -> str:
    """Final day-post text of a closed day, built from the day log (ADR-0004)."""
    design = load_design(design_dir)
    resolved_months = (
        months or load_months_genitive(design_dir / "design.json") or MONTHS_GENITIVE_FALLBACK
    )
    slices = history_slices(events, target=target)
    drafts = build_history_drafts(
        events=events, profile=profile, target=target, months=resolved_months
    )
    summary = (
        summary_lines_for(
            {
                "emergency": slices["emergency/today"],
                "planned": slices["planned/today"],
            },
            profile,
        )
        or []
    )
    weekday = str(design["texts"]["weekdays_upper"][target.weekday()]).lower()
    sections_text = _sections_text_from_drafts(drafts, target)
    return _plain_text(
        target,
        is_forecast=False,
        weekday=weekday,
        summary_lines=[_strip_html(line) for line in summary],
        sections_text=sections_text,
    )


def build_facebook_history_parts(
    *,
    events: dict[str, list[Event]],
    profile: Profile | None,
    target: date,
    months: tuple[str, ...] | None = None,
    design_dir: Path = DESIGN_DIR,
) -> list[str]:
    """Final day-post parts of a closed day, split at block boundaries."""
    design = load_design(design_dir)
    resolved_months = (
        months or load_months_genitive(design_dir / "design.json") or MONTHS_GENITIVE_FALLBACK
    )
    slices = history_slices(events, target=target)
    drafts = build_history_drafts(
        events=events, profile=profile, target=target, months=resolved_months
    )
    summary = (
        summary_lines_for(
            {
                "emergency": slices["emergency/today"],
                "planned": slices["planned/today"],
            },
            profile,
        )
        or []
    )
    weekday = str(design["texts"]["weekdays_upper"][target.weekday()]).lower()
    blocks = _blocks_from_drafts(drafts, target)
    return _message_parts(
        blocks,
        target=target,
        is_forecast=False,
        weekday=weekday,
        summary_lines=[_strip_html(line) for line in summary],
    )


def build_facebook_desireds(
    *,
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    gpv_slices: dict[str, GpvSlice],
    profile: Profile | None,
    ctx: RunContext,
    existing_records: dict[str, dict[str, Any]],
    months: tuple[str, ...] | None = None,
    design_dir: Path = DESIGN_DIR,
) -> tuple[list[DesiredFacebook], list[str]]:
    """Build desired Facebook posts in publication order; returns (desired, frozen)."""
    design = load_design(design_dir)
    design_version = str(design.get("design_version", ""))
    resolved_months = months or load_months_genitive(design_dir / "design.json")
    # Build FB text from raw drafts: rendered Telegram parts carry
    # "продовження N/M" markers and repeated headers that are meaningless
    # in a single Facebook post.
    raw_drafts = build_telegram_drafts(
        snapshot=snapshot,
        address_slices=address_slices,
        profile=profile,
        ctx=ctx,
        months=resolved_months or MONTHS_GENITIVE_FALLBACK,
    )
    desireds: list[DesiredFacebook] = []
    frozen: list[str] = []

    def add(
        key: str,
        role: str,
        target: date,
        message: str,
        images: list[Image.Image],
        sources: tuple[str, ...],
        *,
        part: int | None = None,
    ) -> None:
        image_bytes = _image_hashes(images)
        image_hashes = tuple(hashlib.sha256(data).hexdigest() for data in image_bytes)
        desireds.append(
            DesiredFacebook(
                material_key=key,
                role=role,
                target_date=target,
                message=message,
                images=image_bytes,
                image_hashes=image_hashes,
                content_hash=_content_hash(message, image_hashes),
                source_datasets=sources,
                design_version=design_version,
                part=part,
            )
        )

    for is_forecast, target in ((False, ctx.today), (True, ctx.tomorrow)):
        if is_forecast and ctx.now.hour < 12:
            continue
        suffix = "tomorrow" if is_forecast else "today"
        text_key = (
            f"facebook:{'forecast_post' if is_forecast else 'cover_post'}:{target.isoformat()}"
        )
        summary = summary_lines_for(
            {
                "emergency": address_slices.get(f"emergency/{suffix}"),
                "planned": address_slices.get(f"planned/{suffix}"),
            },
            profile,
        )
        if summary is None:
            frozen.append(text_key)
        else:
            summary_plain = [_strip_html(line) for line in summary]
            weekday_name = str(design["texts"]["weekdays_upper"][target.weekday()]).lower()
            blocks = _blocks_from_drafts(raw_drafts, target)
            if not is_forecast and not blocks:
                # Valid empty day: the same short post as Telegram's emptied
                # posts -- journal title line plus the no-outages sentence.
                header = msg(
                    "facebook.header",
                    date=f"{target:%d.%m.%Y}",
                    weekday=weekday_name,
                    forecast="",
                )
                parts = [
                    f"{header}\n\n"
                    + msg("facebook.empty.no_outages", time=ctx.now.strftime("%H:%M"))
                ]
            else:
                parts = _message_parts(
                    blocks,
                    target=target,
                    is_forecast=is_forecast,
                    weekday=weekday_name,
                    summary_lines=summary_plain,
                )
            if not parts:
                frozen.append(text_key)
            else:
                try:
                    cover = render_facebook_cover(suffix, target, design_dir=design_dir)
                except GraphicsRefused:
                    frozen.append(text_key)
                else:
                    for index, message in enumerate(parts, start=1):
                        add(
                            text_key if index == 1 else f"{text_key}:part{index}",
                            "cover",
                            target,
                            message,
                            [cover] if index == 1 else [],
                            (f"emergency/{suffix}", f"planned/{suffix}"),
                            part=index if len(parts) > 1 else None,
                        )

        gpv_key = (
            f"facebook:forecast_gpv:{target.isoformat()}"
            if is_forecast
            else f"facebook:gpv:{target.isoformat()}"
        )
        gpv_dataset = snapshot.datasets.get(f"gpv/{suffix}")
        if (
            is_forecast
            and gpv_dataset is not None
            and gpv_dataset.status == "waiting"
            and ctx.now.hour < GPV_TOMORROW_EXPECTED_HOUR
        ):
            continue  # expected until evening: forecast set without GPV photo
        model = gpv_slices.get(f"gpv/{suffix}")
        if model is None:
            frozen.append(gpv_key)
            continue
        try:
            images = render_facebook_carousel(
                model,
                created_at=_existing_created(existing_records.get(gpv_key), ctx),
                design_dir=design_dir,
            )
        except GraphicsRefused:
            frozen.append(gpv_key)
            continue
        date_label = target.strftime("%d.%m.%Y")
        weekday_name = str(design["texts"]["weekdays_upper"][target.weekday()]).lower()
        caption = msg("facebook.gpv_caption", date=date_label, weekday=weekday_name)
        if is_forecast:
            caption += " " + msg("facebook.trailer")
        add(gpv_key, "gpv", target, caption, images, (f"gpv/{suffix}",))

    return desireds, frozen
