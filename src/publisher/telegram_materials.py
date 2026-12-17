"""Telegram text material building and safe splitting (TZ sections 3, 4.1, 5).

Graphics materials (cover/GPV photos) are phase 1 step 3; this module owns
text drafts only: summary, city, okrug posts (today + forecast) and the
service status post.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from publisher.messages import msg, msg_list
from publisher.model import (
    AddressSlice,
    Event,
    Profile,
)
from publisher.source import SourceSnapshot
from publisher.timectx import KYIV, RunContext

TELEGRAM_TEXT_LIMIT = 4096
MONTHS_GENITIVE_FALLBACK = msg_list("months_fallback")
UK_ALPHABET = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя"  # i18n: alphabet (sort key)
CATEGORY_TITLES = {
    "emergency": msg("telegram.category.emergency"),
    "planned": msg("telegram.category.planned"),
}
CATEGORY_ORDER = ("emergency", "planned")
FORECAST_TRAILER = msg("telegram.trailer.forecast")
_TAG_RE = re.compile(r"<[^>]+>")


def load_months_genitive(design_json: Path) -> tuple[str, ...]:
    """Read month names (genitive) from design.json, with a safe fallback."""
    try:
        data = json.loads(design_json.read_text(encoding="utf-8"))
        months = data.get("texts", {}).get("months_genitive")
        if (
            isinstance(months, list)
            and len(months) == 12
            and all(isinstance(m, str) for m in months)
        ):
            return tuple(months)
    except (OSError, ValueError, AttributeError):
        pass
    return MONTHS_GENITIVE_FALLBACK


def uk_sort_key(text: str) -> tuple[tuple[int, int], ...]:
    """Ukrainian-alphabet collation key ignoring punctuation and spaces."""
    key: list[tuple[int, int]] = []
    for char in text.lower():
        if char in " \t.'’`’":
            continue
        index = UK_ALPHABET.find(char)
        key.append((index, ord(char)) if index >= 0 else (len(UK_ALPHABET), ord(char)))
    return tuple(key)


def esc(text: str) -> str:
    """Escape user text for Telegram HTML (TZ section 4.1)."""
    return html.escape(text, quote=False)


def visible_len(text: str) -> int:
    """Length as Telegram counts it: after markup parsing, in UTF-16 units."""
    visible = html.unescape(_TAG_RE.sub("", text))
    return len(visible.encode("utf-16-le")) // 2


def content_hash(text: str) -> str:
    """SHA-256 of a material text (state comparison hash)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fmt_time(value: datetime) -> str:
    return value.astimezone(KYIV).strftime("%H:%M")


def _day_label(value: datetime, months: tuple[str, ...]) -> str:
    local = value.astimezone(KYIV)
    return f"{local.day} {months[local.month - 1]}"


def _end_in_day(end: datetime, target: date) -> bool:
    local = end.astimezone(KYIV)
    if local.date() == target:
        return True
    return (
        local.date() == target.fromordinal(target.toordinal() + 1)
        and local.strftime("%H:%M") == "00:00"
    )


def period_label(event: Event, target: date, months: tuple[str, ...]) -> str:
    """Five TZ period forms (section 4.1): dates only outside the target day."""
    start = event.starts_at
    if start is None:
        return msg("telegram.period.unknown")
    start_local = start.astimezone(KYIV)
    start_in = start_local.date() == target
    end = event.ends_at
    if end is None:
        if start_in:
            return msg("telegram.period.until_restored", start=_fmt_time(start))
        return msg(
            "telegram.period.since_until_restored",
            date=_day_label(start, months),
            time=_fmt_time(start),
        )
    end_local = end.astimezone(KYIV)
    if start_in and _end_in_day(end, target):
        return msg("telegram.period.same_day", start=_fmt_time(start), end=_fmt_time(end))
    crosses_year = start_local.year != end_local.year
    start_part = (
        _fmt_time(start)
        if start_in
        else msg("telegram.period.from_date", date=_day_label(start, months), time=_fmt_time(start))
    )
    end_year = f" {end_local.year}" if crosses_year else ""
    end_part = msg(
        "telegram.period.until_date",
        date=_day_label(end, months),
        year=end_year,
        time=_fmt_time(end),
    )
    return msg("telegram.period.range", start=start_part, end=end_part)


@dataclass(frozen=True)
class SectionDraft:
    """One category/interval block inside a text material.

    ``heading_only`` marks a standalone subheading (a settlement name
    inside an okrug post) that is emitted even though it has no body lines.
    """

    heading: str
    lines: tuple[str, ...]
    emergency: bool = False
    heading_only: bool = False


@dataclass(frozen=True)
class MaterialDraft:
    """Unsplit text material before Telegram length splitting."""

    base_key: str
    role: str
    target_date: str | None
    header_lines: tuple[str, ...]
    sections: tuple[SectionDraft, ...] = ()
    trailer_lines: tuple[str, ...] = ()
    source_datasets: tuple[str, ...] = ()
    event_uids: tuple[str, ...] = ()


@dataclass(frozen=True)
class DesiredMaterial:
    """One sendable text part with a stable state material key."""

    material_key: str
    role: str
    target_date: str | None
    text: str
    sha256: str
    part: int | None
    source_datasets: tuple[str, ...] = ()
    event_uids: tuple[str, ...] = ()


def _render_section_chunk(heading: str, lines: tuple[str, ...], emergency: bool) -> list[str]:
    body = [heading, *lines]
    if emergency:
        return [f"<blockquote>{body[0]}", *body[1:], "</blockquote>"]
    return body


def _split_long_line(line: str, capacity: int) -> list[str]:
    """Split one over-long line at comma boundaries (never inside a number)."""
    pieces: list[str] = []
    current = ""
    for segment in line.split(", "):
        candidate = segment if not current else f"{current}, {segment}"
        if visible_len(candidate) <= capacity or not current:
            current = candidate
        else:
            pieces.append(current)
            current = segment
    if current:
        pieces.append(current)
    return pieces or [line]


def render_drafts(drafts: list[MaterialDraft]) -> list[DesiredMaterial]:
    """Split drafts into Telegram-sized parts with stable part keys."""
    desired: list[DesiredMaterial] = []
    for draft in drafts:
        parts = _split_draft(draft)
        for index, text in enumerate(parts, start=1):
            desired.append(
                DesiredMaterial(
                    material_key=f"{draft.base_key}:part{index}",
                    role=draft.role,
                    target_date=draft.target_date,
                    text=text,
                    sha256=content_hash(text),
                    part=index,
                    source_datasets=draft.source_datasets,
                    event_uids=draft.event_uids,
                )
            )
    return desired


def _split_draft(draft: MaterialDraft) -> list[str]:
    header = list(draft.header_lines)
    trailer = list(draft.trailer_lines)

    def render(part_chunks: list[tuple[str, tuple[str, ...], bool]], marker: str | None) -> str:
        lines: list[str] = []
        lines.extend(header)
        for heading, chunk_lines, emergency in part_chunks:
            lines.extend(_render_section_chunk(heading, chunk_lines, emergency))
        if marker:
            lines.append(marker)
        lines.extend(trailer)
        return "\n".join(lines)

    if not draft.sections:
        body = list(header)
        header = []
        chunks: list[tuple[str, tuple[str, ...], bool]] = [("", tuple(body), False)]
        return [render(chunks, None)]

    reserve = visible_len(msg("telegram.continuation_reserve")) + 12
    overhead = visible_len("\n".join(header)) + visible_len("\n".join(trailer)) + reserve + 2
    capacity = max(64, TELEGRAM_TEXT_LIMIT - overhead)

    parts: list[list[tuple[str, tuple[str, ...], bool]]] = []
    current: list[tuple[str, tuple[str, ...], bool]] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        if current:
            parts.append(current)
        current = []
        current_len = 0

    for s_idx, section in enumerate(draft.sections):
        if section.heading_only:
            heading_len = visible_len(section.heading) + 1
            # Keep the subheading with at least the first following address
            # line so a part never ends with a bare settlement name.
            next_need = 0
            for following in draft.sections[s_idx + 1 :]:
                if following.heading_only:
                    break
                if following.lines:
                    next_need = (
                        visible_len(following.heading) + 1 + visible_len(following.lines[0]) + 1
                    )
                    break
            if current and current_len + heading_len + next_need > capacity:
                flush()
            current.append((section.heading, (), section.emergency))
            current_len += heading_len
            continue
        lines: list[str] = list(section.lines)
        index = 0
        while index < len(lines):
            line = lines[index]
            line_len = visible_len(line) + 1
            if current and current_len + line_len > capacity:
                flush()
                continue
            if not current and line_len > capacity:
                for piece in _split_long_line(line, capacity):
                    parts.append([(section.heading, (piece,), section.emergency)])
                index += 1
                continue
            # Append into the trailing chunk of the same section when possible.
            if (
                current
                and current[-1][0] == section.heading
                and current[-1][2] == section.emergency
            ):
                heading0, existing, emergency0 = current[-1]
                current[-1] = (heading0, existing + (line,), emergency0)
            else:
                current.append((section.heading, (line,), section.emergency))
                current_len += visible_len(section.heading) + 1
            current_len += line_len
            index += 1
    flush()
    if not parts:
        parts = [[]]

    def marker(index: int, total: int) -> str | None:
        return msg("telegram.continuation", index=index, total=total) if total > 1 else None

    def rendered(index: int) -> str:
        return render(parts[index - 1], marker(index, len(parts)))

    # The running length above can drift from the rendered text (the blockquote
    # wrapper adds a line per emergency block) and the heading of a new block is
    # added without a capacity check. Enforce the hard Telegram limit on the
    # rendered part by moving trailing blocks to the next part.
    for _ in range(1000):
        over = next(
            (
                index
                for index in range(len(parts))
                if visible_len(rendered(index + 1)) > TELEGRAM_TEXT_LIMIT
            ),
            None,
        )
        if over is None:
            break
        chunks = parts[over]
        if len(chunks) > 1:
            moved = chunks.pop()
            if over + 1 < len(parts):
                parts[over + 1].insert(0, moved)
            else:
                parts.append([moved])
            continue
        heading, block_lines, emergency = chunks[0]
        if len(block_lines) <= 1:
            break
        half = len(block_lines) // 2
        parts[over] = [(heading, block_lines[:half], emergency)]
        parts.insert(over + 1, [(heading, block_lines[half:], emergency)])

    total = len(parts)
    return [render(part, marker(index, total)) for index, part in enumerate(parts, start=1)]


def _address_line(event: Event, street: str, houses_display: str) -> str:
    del event  # grouping context only; line content is source-verbatim
    if houses_display:
        return msg("telegram.address.with_houses", street=esc(street), houses=esc(houses_display))
    return msg("telegram.address.plain", street=esc(street))


def _interval_sections(
    events: list[Event], target: date, months: tuple[str, ...]
) -> tuple[tuple[SectionDraft, ...], tuple[str, ...]]:
    """Group one settlement's events into interval sections; returns uids."""
    ordered = sorted(
        events,
        key=lambda e: (
            e.starts_at or datetime.max.replace(tzinfo=KYIV),
            e.ends_at or datetime.max.replace(tzinfo=KYIV),
        ),
    )
    groups: dict[tuple[str, str], list[Event]] = {}
    for event in ordered:
        key = (period_label(event, target, months), event.kind)
        groups.setdefault(key, []).append(event)
    sections: list[SectionDraft] = []
    uids: list[str] = []
    for (label, kind), group in groups.items():
        seen: set[str] = set()
        lines: list[str] = []
        for event in group:
            uids.append(event.event_uid)
            for address in event.addresses:
                line = _address_line(event, address.street, address.houses_display)
                if line not in seen:
                    seen.add(line)
                    lines.append(line)
        heading = f"<b>{esc(CATEGORY_TITLES.get(kind, kind.upper()))} {esc(label)}</b>"
        if any(e.is_overdue for e in group):
            lines.append(msg("telegram.overdue"))
        sections.append(
            SectionDraft(heading=heading, lines=tuple(lines), emergency=(kind == "emergency"))
        )
    return tuple(sections), tuple(dict.fromkeys(uids))


def _settlement_display(
    profile: Profile | None, settlement_id: str, fallback: str
) -> tuple[str, str]:
    """Return (display name with prefix, bare name) for a settlement."""
    info = profile.settlements.get(settlement_id) if profile else None
    if info is not None:
        prefix = f"{info.prefix} " if info.prefix else ""
        return f"{prefix}{info.name}", info.name
    bare = re.sub(r"^[^\s.]+\\.\s*", "", fallback)
    return fallback, bare


def build_telegram_drafts(
    *,
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    profile: Profile | None,
    ctx: RunContext,
    months: tuple[str, ...] = MONTHS_GENITIVE_FALLBACK,
) -> list[MaterialDraft]:
    """Build today + forecast text drafts and append the status draft last."""
    drafts: list[MaterialDraft] = []
    for is_forecast, target in ((False, ctx.today), (True, ctx.tomorrow)):
        if is_forecast and ctx.now.hour < 12:
            continue  # forecast materials only after 12:00 Europe/Kyiv (TZ section 5)
        drafts.extend(
            _build_day_drafts(snapshot, address_slices, profile, target, is_forecast, months)
        )
    # Status post is a photo material since step 3 (photo_materials.py).
    return drafts


def history_slices(events: dict[str, list[Event]], *, target: date) -> dict[str, AddressSlice]:
    """Wrap day-log events as address slices for the closed day (ADR-0003)."""
    date_iso = target.isoformat()
    return {
        f"{category}/today": AddressSlice(
            key=f"{category}/history",
            date=date_iso,
            status="ok",
            events=tuple(events.get(category, [])),
        )
        for category in CATEGORY_ORDER
    }


def build_history_drafts(
    *,
    events: dict[str, list[Event]],
    profile: Profile | None,
    target: date,
    months: tuple[str, ...] = MONTHS_GENITIVE_FALLBACK,
) -> list[MaterialDraft]:
    """Build the final archive drafts of one closed day from the day log."""
    return _build_day_drafts(
        SourceSnapshot(),
        history_slices(events, target=target),
        profile,
        target,
        False,
        months,
    )


def summary_lines_for(
    slices: dict[str, AddressSlice | None], profile: Profile | None
) -> list[str] | None:
    """Summary lines (planned/emergency settlement lists), or None if not both usable."""
    if slices.get("emergency") is None or slices.get("planned") is None:
        return None
    lines: list[str] = []
    for cat in ("planned", "emergency"):
        model = slices[cat]
        assert model is not None
        names: list[str] = []
        seen_ids: set[str] = set()
        for event in model.events:
            sid = event.territory.settlement_id
            if sid not in seen_ids:
                seen_ids.add(sid)
                display, _bare = _settlement_display(profile, sid, event.territory.settlement)
                names.append(display)
        names.sort(key=uk_sort_key)
        label = msg(
            "telegram.summary.planned" if cat == "planned" else "telegram.summary.emergency"
        )
        value = ", ".join(esc(n) for n in names) if names else msg("telegram.summary.none")
        lines.append(msg("telegram.summary.line", label=label, value=value))
    return lines


def cover_caption(target: date, *, is_forecast: bool, summary_lines: list[str] | None) -> str:
    """Cover photo caption (merged summary when it fits the 1024 limit)."""
    parts: list[str] = []
    header_key = "telegram.cover.forecast" if is_forecast else "telegram.cover.today"
    parts.append(msg(header_key, date=target.strftime("%d.%m.%Y")))
    if summary_lines:
        parts.extend(summary_lines)
    if is_forecast:
        parts.append(FORECAST_TRAILER)
    return "\n".join(parts)


def summary_fits_caption(target: date, *, is_forecast: bool, summary_lines: list[str]) -> bool:
    """True when the merged summary fits the Telegram photo caption limit."""
    return (
        visible_len(cover_caption(target, is_forecast=is_forecast, summary_lines=summary_lines))
        <= 1024
    )


def _build_day_drafts(
    snapshot: SourceSnapshot,
    address_slices: dict[str, AddressSlice],
    profile: Profile | None,
    target: date,
    is_forecast: bool,
    months: tuple[str, ...],
) -> list[MaterialDraft]:
    drafts: list[MaterialDraft] = []
    date_iso = target.isoformat()
    trailer = (FORECAST_TRAILER,) if is_forecast else ()
    # Forecast materials live in their own key space (ADR-0002) so they never
    # turn into the next day's journal by "changing clothes".
    key_prefix = "telegram:forecast:" if is_forecast else "telegram:"

    def header(title: str) -> tuple[str, ...]:
        return (title,)

    suffix = "tomorrow" if is_forecast else "today"
    slices = {cat: address_slices.get(f"{cat}/{suffix}") for cat in CATEGORY_ORDER}

    # Summary lives in the cover caption when it fits (one post, not two);
    # a separate summary text post is built only when it would overflow.
    summary_lines = summary_lines_for(slices, profile)
    if summary_lines is not None and not summary_fits_caption(
        target, is_forecast=is_forecast, summary_lines=summary_lines
    ):
        drafts.append(
            MaterialDraft(
                base_key=f"{key_prefix}summary:{date_iso}",
                role="summary",
                target_date=date_iso,
                header_lines=tuple(summary_lines),
                trailer_lines=trailer,
                source_datasets=(
                    f"emergency/{suffix}",
                    f"planned/{suffix}",
                ),
            )
        )

    # City posts (administrative center events).
    admin_ids = _admin_settlement_ids(address_slices, profile)
    for cat in CATEGORY_ORDER:
        model = slices[cat]
        if model is None:
            continue
        events = [e for e in model.events if e.territory.settlement_id in admin_ids]
        if not events:
            continue
        admin_id = sorted(admin_ids)[0]
        # The heading comes from the community profile; the source name is only
        # a fallback when the profile lacks the settlement.
        title, _bare = _settlement_display(profile, admin_id, events[0].territory.settlement)
        sections, uids = _interval_sections(events, target, months)
        drafts.append(
            MaterialDraft(
                base_key=f"{key_prefix}city:{date_iso}:{cat}:{admin_id}",
                role="city",
                target_date=date_iso,
                header_lines=header(f"<b>{esc(title)}</b>"),
                sections=sections,
                trailer_lines=trailer,
                source_datasets=(model.key,),
                event_uids=uids,
            )
        )

    # Okrug posts grouped by okrug.
    for cat in CATEGORY_ORDER:
        model = slices[cat]
        if model is None:
            continue
        groups = _okrug_groups(model, profile, exclude_ids=admin_ids)
        for group in groups:
            group_sections: list[SectionDraft] = []
            group_uids: list[str] = []
            for settlement_id in group.settlement_ids:
                s_events = group.events_by_settlement[settlement_id]
                display = group.names[settlement_id]
                s_sections, s_uids = _interval_sections(s_events, target, months)
                if any(s.lines for s in s_sections):
                    group_sections.append(
                        SectionDraft(
                            heading=f"<b>{esc(display)}</b>",
                            lines=(),
                            emergency=False,
                            heading_only=True,
                        )
                    )
                group_sections.extend(s_sections)
                group_uids.extend(s_uids)
            drafts.append(
                MaterialDraft(
                    base_key=f"{key_prefix}okrug:{date_iso}:{cat}:{group.key}",
                    role="okrug",
                    target_date=date_iso,
                    header_lines=header(f"<b>{esc(group.title)}</b>"),
                    sections=tuple(group_sections),
                    trailer_lines=trailer,
                    source_datasets=(model.key,),
                    event_uids=tuple(dict.fromkeys(group_uids)),
                )
            )
    return drafts


def _admin_settlement_ids(
    address_slices: dict[str, AddressSlice], profile: Profile | None
) -> set[str]:
    ids: set[str] = set()
    if profile is not None:
        for info in profile.settlements.values():
            if info.okrug_id is None:
                ids.add(info.settlement_id)
    for model in address_slices.values():
        for event in model.events:
            if event.territory.unit_type == "administrative_center":
                ids.add(event.territory.settlement_id)
    return ids


@dataclass
class _OkrugGroup:
    key: str
    title: str
    title_uk: str
    settlement_ids: list[str] = field(default_factory=list)
    events_by_settlement: dict[str, list[Event]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    bare: dict[str, str] = field(default_factory=dict)


def _okrug_groups(
    model: AddressSlice, profile: Profile | None, exclude_ids: set[str]
) -> list[_OkrugGroup]:
    by_key: dict[str, _OkrugGroup] = {}
    for event in model.events:
        sid = event.territory.settlement_id
        if sid in exclude_ids:
            continue
        info = profile.settlements.get(sid) if profile else None
        okrug_id = (info.okrug_id if info else None) or event.territory.okrug_id
        okrug_name = (
            (info.okrug_name if info else None)
            or event.territory.okrug_name
            or msg("telegram.okrug.other_settlements")
        )
        group_key = okrug_id or f"name-{okrug_name}"
        group = by_key.setdefault(
            group_key,
            _OkrugGroup(
                key=group_key,
                title_uk=okrug_name,
                title=okrug_name
                if okrug_name == msg("telegram.okrug.other_settlements")
                or msg("telegram.okrug.starostynskyi") in okrug_name.lower()
                else msg("telegram.okrug.starostynskyi_title", name=okrug_name),
            ),
        )
        if sid not in group.events_by_settlement:
            group.settlement_ids.append(sid)
            group.events_by_settlement[sid] = []
            display, bare = _settlement_display(profile, sid, event.territory.settlement)
            group.names[sid] = display
            group.bare[sid] = bare
        group.events_by_settlement[sid].append(event)
    groups = list(by_key.values())
    for group in groups:
        group.settlement_ids.sort(key=lambda sid: uk_sort_key(group.bare[sid]))
    groups.sort(key=lambda g: uk_sort_key(g.title_uk))
    return groups


def status_state(snapshot: SourceSnapshot, ctx: RunContext) -> tuple[str, list[str]]:
    """Compute the service status text state and restriction lines."""
    restrictions: list[str] = []
    today_results = [
        snapshot.datasets.get("emergency/today"),
        snapshot.datasets.get("planned/today"),
    ]
    gpv_today = snapshot.datasets.get("gpv/today")
    unavailable = any(
        r is None
        or r.error is not None
        or r.status in {"stale", "error", "canceled", "unavailable"}
        for r in today_results
    )
    waiting = any(r is not None and r.status == "waiting" for r in today_results)
    if gpv_today is None or gpv_today.error is not None or not gpv_today.usable:
        restrictions.append(msg("telegram.status.restriction.gpv_stale"))
    if waiting or any(r is not None and r.error is not None for r in today_results):
        restrictions.append(msg("telegram.status.restriction.okrugs_waiting"))
    if ctx.now.hour >= 12:
        tomorrow = [
            snapshot.datasets.get("emergency/tomorrow"),
            snapshot.datasets.get("planned/tomorrow"),
        ]
        if any(r is None or not r.usable for r in tomorrow):
            restrictions.append(msg("telegram.status.restriction.forecast_waiting"))
    if snapshot.profile_error:
        restrictions.append(msg("telegram.status.restriction.profile_unavailable"))
    if unavailable:
        state = msg("telegram.status.state.unavailable")
    elif waiting or restrictions:
        state = msg("telegram.status.state.clarifying")
    else:
        state = msg("telegram.status.state.active")
    return state, restrictions


def status_caption(snapshot: SourceSnapshot, ctx: RunContext) -> tuple[str, tuple[str, ...]]:
    """Caption lines for the status photo post; returns (caption, restrictions)."""
    state, restrictions = status_state(snapshot, ctx)
    stamp = ctx.now.strftime("%H:%M, %d.%m.%Y")
    lines = [
        msg("telegram.status.caption.qr"),
        msg("telegram.status.caption.state", state=esc(state)),
    ]
    for restriction in restrictions[:3]:
        lines.append(msg("telegram.status.caption.restriction", restriction=esc(restriction)))
    if len(restrictions) > 3:
        lines.append(msg("telegram.status.caption.restrictions_more"))
    lines.append(msg("telegram.status.caption.updated", stamp=stamp))
    return "\n".join(lines), tuple(restrictions)
