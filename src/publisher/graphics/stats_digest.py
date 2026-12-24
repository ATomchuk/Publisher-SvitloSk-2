"""Deterministic 1080x1350 statistical digest card (Pillow, no browser/Qt).

The card is drawn entirely with Pillow from the brand palette, fonts, icon and
QR URL in ``design/design.json`` (the file is only read, never modified).  It
renders the same bytes for the same payload; no network, browser, clock or
random source is involved.

Weekly layout: hero combined average per day, 7 GPV day bars, emergency and
planned cards, top-3 okrugs, footer with source/period/completeness/URL.
Monthly layout: hero combined average per day, 4..6 calendar fragment bars
(``weeks[]``), the same emergency/planned cards and top-3 okrugs.

Partial/invalid payloads raise :class:`ValueError` via the shared validation in
:mod:`publisher.stats_digest_materials`; nothing is rendered for them.

Traceability: REQ-STATS-006, INV-STATS-003.
"""

from __future__ import annotations

import io
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFont

from publisher.graphics.design import DESIGN_DIR, FONT_FILES
from publisher.messages import msg
from publisher.stats_digest_materials import (
    SUBQUEUE_ORDER,
    WEEKLY_TELEGRAM_SLOTS,
    DigestData,
    SectionDigestData,
    StatsKind,
    day_month_label,
    duration_parts,
    extract_digest_data,
    format_compact_hours,
    format_decimal,
    format_duration_uk,
    format_int,
    format_pct,
    period_label,
    plural_days,
    plural_events,
    plural_houses,
    plural_word,
    range_label,
    weekday_label,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CARD_WIDTH = 1080
CARD_HEIGHT = 1350


def _hex_rgb(value: object, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    """Parse a ``#RRGGBB`` hex color into an RGB tuple, else return ``fallback``."""
    if not isinstance(value, str):
        return fallback
    text = value.strip().lstrip("#")
    if len(text) != 6:
        return fallback
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError:
        return fallback


def _mix(
    first: tuple[int, int, int], second: tuple[int, int, int], amount: float
) -> tuple[int, int, int]:
    """Linear blend: amount=0 -> first, amount=1 -> second."""
    return (
        int(round(first[0] + (second[0] - first[0]) * amount)),
        int(round(first[1] + (second[1] - first[1]) * amount)),
        int(round(first[2] + (second[2] - first[2]) * amount)),
    )


def _nice_ceiling(value: float) -> float:
    """Round a chart maximum up to a readable axis ceiling."""
    if value <= 0:
        return 1.0
    target = value * 1.1
    if target <= 2:
        step = 0.5
    elif target <= 15:
        step = 1.0
    elif target <= 30:
        step = 2.0
    elif target <= 100:
        step = 5.0
    else:
        step = 10.0
    return float(math.ceil(target / step) * step)


def _display_url(url: str) -> str:
    """Short human-readable URL for the footer (scheme and trailing slash stripped)."""
    text = url.strip()
    for prefix in ("https://", "http://"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
    return text.rstrip("/")


def _capitalized(text: str) -> str:
    """Capitalize the first letter when the label starts a line or a card title."""
    if text[:1].isalpha():
        return text[:1].upper() + text[1:]
    return text


@dataclass(frozen=True)
class DigestPalette:
    """Brand colors mirrored from ``design.json`` (defaults match design 1.8)."""

    canvas: tuple[int, int, int] = (246, 242, 234)
    card: tuple[int, int, int] = (255, 255, 255)
    card_border: tuple[int, int, int] = (230, 223, 211)
    divider: tuple[int, int, int] = (239, 233, 221)
    orange: tuple[int, int, int] = (238, 114, 33)
    graphite: tuple[int, int, int] = (30, 41, 59)
    muted: tuple[int, int, int] = (100, 116, 139)
    body: tuple[int, int, int] = (71, 85, 105)
    chip_bg: tuple[int, int, int] = (246, 242, 234)
    chip_border: tuple[int, int, int] = (226, 217, 201)
    warm_bg: tuple[int, int, int] = (255, 244, 235)
    warm_border: tuple[int, int, int] = (246, 200, 164)
    warm_text: tuple[int, int, int] = (217, 93, 16)
    dial_track: tuple[int, int, int] = (244, 239, 230)


@dataclass(frozen=True)
class DigestFonts:
    """Font files (relative to the design fonts directory) for each slot."""

    black: str = "Roboto-Black.ttf"
    bold: str = "Roboto-Bold.ttf"
    medium: str = "Roboto-Medium.ttf"
    regular: str = "OpenSans-Regular.ttf"
    semibold: str = "OpenSans-SemiBold.ttf"
    sans_bold: str = "OpenSans-Bold.ttf"
    extra_bold: str = "OpenSans-ExtraBold.ttf"


@dataclass(frozen=True)
class StatsDigestCardSpec:
    """Card geometry plus brand palette/fonts/URL read from ``design.json``."""

    width: int = CARD_WIDTH
    height: int = CARD_HEIGHT
    palette: DigestPalette = field(default_factory=DigestPalette)
    fonts: DigestFonts = field(default_factory=DigestFonts)
    fonts_dir: Path = DESIGN_DIR / "fonts"
    qr_url: str = ""
    icon_path: Path | None = None

    @classmethod
    def from_design(cls, path: Path | None = None) -> StatsDigestCardSpec:
        """Load palette, font files, icon and QR URL from design.json."""
        design_path = path or (DESIGN_DIR / "design.json")
        try:
            data = json.loads(design_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(data, Mapping):
            return cls()
        defaults = DigestPalette()
        raw_palette = data.get("palette")
        palette_map: Mapping[str, Any] = raw_palette if isinstance(raw_palette, Mapping) else {}
        palette = DigestPalette(
            canvas=_hex_rgb(palette_map.get("canvas"), defaults.canvas),
            card=_hex_rgb(palette_map.get("card"), defaults.card),
            card_border=_hex_rgb(palette_map.get("card_border"), defaults.card_border),
            divider=_hex_rgb(palette_map.get("divider"), defaults.divider),
            orange=_hex_rgb(palette_map.get("state_on"), defaults.orange),
            graphite=_hex_rgb(palette_map.get("state_off"), defaults.graphite),
            muted=_hex_rgb(palette_map.get("secondary"), defaults.muted),
            body=_hex_rgb(palette_map.get("body_text"), defaults.body),
            chip_bg=_hex_rgb(palette_map.get("chip_bg"), defaults.chip_bg),
            chip_border=_hex_rgb(palette_map.get("chip_border"), defaults.chip_border),
            warm_bg=_hex_rgb(palette_map.get("warm_bg"), defaults.warm_bg),
            warm_border=_hex_rgb(palette_map.get("warm_border"), defaults.warm_border),
            warm_text=_hex_rgb(palette_map.get("warm_text"), defaults.warm_text),
            dial_track=_hex_rgb(palette_map.get("dial_track"), defaults.dial_track),
        )

        files: dict[tuple[str, int], str] = dict(FONT_FILES)
        raw_fonts = data.get("fonts")
        if isinstance(raw_fonts, Mapping):
            raw_files = raw_fonts.get("files")
            if isinstance(raw_files, list):
                for item in raw_files:
                    if not isinstance(item, Mapping):
                        continue
                    family = item.get("family")
                    weight = item.get("weight")
                    filename = item.get("file")
                    if (
                        isinstance(family, str)
                        and isinstance(weight, int)
                        and isinstance(filename, str)
                    ):
                        files[(family, weight)] = filename
        fonts = DigestFonts(
            black=files.get(("Roboto", 900), "Roboto-Black.ttf"),
            bold=files.get(("Roboto", 700), "Roboto-Bold.ttf"),
            medium=files.get(("Roboto", 500), "Roboto-Medium.ttf"),
            regular=files.get(("Open Sans", 400), "OpenSans-Regular.ttf"),
            semibold=files.get(("Open Sans", 600), "OpenSans-SemiBold.ttf"),
            sans_bold=files.get(("Open Sans", 700), "OpenSans-Bold.ttf"),
            extra_bold=files.get(("Open Sans", 800), "OpenSans-ExtraBold.ttf"),
        )

        fonts_dir = DESIGN_DIR / "fonts"
        if isinstance(raw_fonts, Mapping) and isinstance(raw_fonts.get("directory"), str):
            fonts_dir = REPO_ROOT / raw_fonts["directory"]

        raw_qr = data.get("qr")
        qr_map: Mapping[str, Any] = raw_qr if isinstance(raw_qr, Mapping) else {}
        raw_url = qr_map.get("url")
        qr_url = raw_url.strip() if isinstance(raw_url, str) else ""
        qr_icon = qr_map.get("center_icon")
        icon_path: Path | None = None
        icon_name = qr_icon if isinstance(qr_icon, str) else "icon-cutout-orange.png"
        raw_assets = data.get("assets")
        if isinstance(raw_assets, Mapping) and isinstance(raw_assets.get("directory"), str):
            icon_path = REPO_ROOT / raw_assets["directory"] / str(icon_name)
        else:
            icon_path = design_path.parent / "assets" / str(icon_name)
        if not icon_path.exists():
            icon_path = None
        return cls(
            palette=palette,
            fonts=fonts,
            fonts_dir=fonts_dir,
            qr_url=qr_url,
            icon_path=icon_path,
        )


@dataclass(frozen=True)
class DigestTextBox:
    """One drawn text run and its pixel bounds (used by layout tests)."""

    slot: str
    text: str
    x0: int
    y0: int
    x1: int
    y1: int


class _Painter:
    """Thin text helper: caches fonts, shrinks to fit, records text bounds."""

    def __init__(self, image: Image.Image, spec: StatsDigestCardSpec) -> None:
        self.image = image
        self.draw = ImageDraw.Draw(image)
        self.spec = spec
        self.boxes: list[DigestTextBox] = []
        self._fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def font(self, filename: str, size: int) -> ImageFont.FreeTypeFont:
        key = (filename, size)
        cached = self._fonts.get(key)
        if cached is None:
            cached = ImageFont.truetype(str(self.spec.fonts_dir / filename), size=size)
            self._fonts[key] = cached
        return cached

    def length(self, text: str, *, font: str, size: int) -> int:
        return int(round(self.draw.textlength(text, font=self.font(font, size))))

    def _fitted_font(
        self, text: str, font: str, size: int, max_width: int, min_size: int
    ) -> ImageFont.FreeTypeFont:
        fitted = size
        while fitted > min_size:
            candidate = self.font(font, fitted)
            if self.draw.textlength(text, font=candidate) <= max_width:
                return candidate
            fitted = max(min_size, fitted - 2)
        return self.font(font, min_size)

    def text(
        self,
        xy: tuple[int, int],
        text: str,
        *,
        font: str,
        size: int,
        fill: tuple[int, int, int],
        slot: str,
        anchor: str = "ls",
        max_width: int | None = None,
        min_size: int = 12,
    ) -> int:
        """Draw text and return its rightmost x coordinate."""
        face = self.font(font, size)
        if max_width is not None and self.draw.textlength(text, font=face) > max_width:
            face = self._fitted_font(text, font, size, max_width, min_size)
        bbox = self.draw.textbbox(xy, text, font=face, anchor=anchor)
        self.draw.text(xy, text, font=face, fill=fill, anchor=anchor)
        self.boxes.append(
            DigestTextBox(
                slot=slot,
                text=text,
                x0=int(round(bbox[0])),
                y0=int(round(bbox[1])),
                x1=int(round(bbox[2])),
                y1=int(round(bbox[3])),
            )
        )
        return int(round(bbox[2]))


def _draw_header(
    p: _Painter, data: DigestData, spec: StatsDigestCardSpec, left: int, right: int
) -> None:
    palette = spec.palette
    fonts = spec.fonts
    eyebrow_x = left
    if spec.icon_path is not None and spec.icon_path.exists():
        try:
            with Image.open(spec.icon_path) as source_icon:
                icon = source_icon.convert("RGBA").resize((46, 46), Image.Resampling.LANCZOS)
            p.image.paste(icon, (left, 56), icon)
            eyebrow_x = left + 60
        except OSError:
            eyebrow_x = left
    eyebrow = (
        msg("stats_digest.card.eyebrow.weekly")
        if data.kind == "weekly"
        else msg("stats_digest.card.eyebrow.monthly")
    )
    p.text(
        (eyebrow_x, 88),
        eyebrow,
        font=fonts.sans_bold,
        size=22,
        fill=palette.orange,
        slot="eyebrow",
        max_width=right - eyebrow_x - 180,
        min_size=16,
    )

    badge_text = msg(
        "stats_digest.card.badge", covered=data.covered_days, expected=data.expected_days
    )
    badge_width = p.length(badge_text, font=fonts.bold, size=24) + 44
    badge_height = 48
    badge_x0 = right - badge_width
    badge_y0 = 60
    p.draw.rounded_rectangle(
        (badge_x0, badge_y0, right, badge_y0 + badge_height),
        radius=badge_height // 2,
        fill=palette.warm_bg,
        outline=palette.warm_border,
        width=2,
    )
    p.text(
        (badge_x0 + badge_width // 2, badge_y0 + badge_height // 2),
        badge_text,
        font=fonts.bold,
        size=24,
        fill=palette.warm_text,
        slot="badge",
        anchor="mm",
    )

    period = _capitalized(period_label(data.kind, data.period))
    p.text(
        (left, 166),
        period,
        font=fonts.bold,
        size=58,
        fill=palette.graphite,
        slot="title",
        max_width=right - left,
        min_size=36,
    )
    p.text(
        (left, 202),
        msg("stats_digest.card.community"),
        font=fonts.regular,
        size=24,
        fill=palette.body,
        slot="community",
        max_width=right - left,
        min_size=18,
    )


def _draw_hero(
    p: _Painter, data: DigestData, spec: StatsDigestCardSpec, left: int, right: int
) -> None:
    palette = spec.palette
    fonts = spec.fonts
    p.draw.rounded_rectangle(
        (left, 220, right, 446),
        radius=26,
        fill=palette.warm_bg,
        outline=palette.warm_border,
        width=2,
    )
    hero_x = left + 32
    number_right = p.text(
        (hero_x, 356),
        format_decimal(data.avg_daily_hours),
        font=fonts.black,
        size=104,
        fill=palette.graphite,
        slot="hero_value",
        max_width=400,
        min_size=64,
    )
    p.text(
        (number_right + 14, 352),
        msg("stats_digest.card.hero.unit_daily"),
        font=fonts.bold,
        size=32,
        fill=palette.body,
        slot="hero_unit",
        max_width=220,
    )
    p.text(
        (hero_x, 396),
        msg("stats_digest.card.hero.caption"),
        font=fonts.semibold,
        size=23,
        fill=palette.body,
        slot="hero_caption",
        max_width=490,
        min_size=17,
    )
    p.text(
        (hero_x, 432),
        msg("stats_digest.card.hero.footnote"),
        font=fonts.regular,
        size=17,
        fill=palette.muted,
        slot="hero_footnote",
        max_width=right - 30 - hero_x,
        min_size=13,
    )

    p.draw.line((636, 252, 636, 414), fill=palette.warm_border, width=2)
    column_x = 664
    total_value = msg(
        "stats_digest.card.hero.total_value", value=format_decimal(data.avg_hours_per_house)
    )
    total_caption = (
        msg("stats_digest.card.hero.total_caption_weekly")
        if data.kind == "weekly"
        else msg("stats_digest.card.hero.total_caption_monthly")
    )
    coverage_value = msg("stats_digest.card.hero.coverage_value", pct=format_pct(data.affected_pct))
    coverage_caption = msg(
        "stats_digest.card.hero.coverage_caption",
        affected=format_int(data.affected_houses),
        total=format_int(data.total_registry_houses),
    )
    p.text(
        (column_x, 304),
        total_value,
        font=fonts.bold,
        size=36,
        fill=palette.graphite,
        slot="hero_total",
        max_width=330,
        min_size=24,
    )
    p.text(
        (column_x, 336),
        total_caption,
        font=fonts.regular,
        size=18,
        fill=palette.muted,
        slot="hero_total_caption",
        max_width=330,
        min_size=14,
    )
    p.text(
        (column_x, 384),
        coverage_value,
        font=fonts.bold,
        size=36,
        fill=palette.graphite,
        slot="hero_coverage",
        max_width=330,
        min_size=24,
    )
    p.text(
        (column_x, 416),
        coverage_caption,
        font=fonts.regular,
        size=18,
        fill=palette.muted,
        slot="hero_coverage_caption",
        max_width=336,
        min_size=13,
    )


def _draw_bars(
    p: _Painter, data: DigestData, spec: StatsDigestCardSpec, left: int, right: int
) -> None:
    palette = spec.palette
    fonts = spec.fonts
    bars_title = (
        msg("stats_digest.card.bars.title_weekly")
        if data.kind == "weekly"
        else msg("stats_digest.card.bars.title_monthly")
    )
    bars_caption = (
        msg("stats_digest.card.bars.caption_weekly")
        if data.kind == "weekly"
        else msg("stats_digest.card.bars.caption_monthly")
    )
    p.text(
        (left, 492),
        bars_title,
        font=fonts.bold,
        size=28,
        fill=palette.graphite,
        slot="bars_title",
        max_width=480,
        min_size=20,
    )
    p.text(
        (right, 492),
        bars_caption,
        font=fonts.regular,
        size=18,
        fill=palette.muted,
        slot="bars_caption",
        anchor="rs",
        max_width=440,
        min_size=14,
    )

    baseline_y = 720
    plot_top = 550
    max_bar_height = 152
    if data.kind == "weekly":
        values: list[float | None] = [day.avg_outage_hours for day in data.gpv_days]
    else:
        values = [week.avg_daily_hours for week in data.week_bars]
    numeric = [value for value in values if value is not None]
    scale_max = _nice_ceiling(max(numeric) if numeric else 0.0)
    count = len(values)
    slot_width = (right - left) / count
    bar_width = int(min(100, max(54, round(slot_width * 0.46))))
    radius = min(14, bar_width // 2)

    for index, value in enumerate(values):
        center_x = int(round(left + slot_width * (index + 0.5)))
        x0 = center_x - bar_width // 2
        x1 = center_x + bar_width // 2
        p.draw.rounded_rectangle(
            (x0, plot_top, x1, baseline_y), radius=radius, fill=palette.dial_track
        )
        if value is None:
            bar_top = baseline_y - 6
            label = msg("stats_digest.day.none")
            label_fill = palette.muted
        else:
            height_px = int(round(value / scale_max * max_bar_height)) if scale_max > 0 else 0
            height_px = max(height_px, 6 if value > 0 else 5)
            bar_top = baseline_y - height_px
            p.draw.rounded_rectangle(
                (x0, bar_top, x1, baseline_y),
                radius=radius,
                fill=palette.orange if value > 0 else palette.card_border,
            )
            label = format_decimal(value)
            label_fill = palette.graphite
        p.text(
            (center_x, bar_top - 10),
            label,
            font=fonts.bold,
            size=22,
            fill=label_fill,
            slot="bar_value",
            anchor="ms",
        )
        if data.kind == "weekly":
            day = data.gpv_days[index].day
            p.text(
                (center_x, 756),
                weekday_label(day),
                font=fonts.sans_bold,
                size=21,
                fill=palette.graphite,
                slot="bar_axis",
                anchor="ms",
            )
            p.text(
                (center_x, 782),
                f"{day.day:02d}.{day.month:02d}",
                font=fonts.regular,
                size=17,
                fill=palette.muted,
                slot="bar_axis_date",
                anchor="ms",
            )
        else:
            week = data.week_bars[index]
            p.text(
                (center_x, 756),
                range_label(week.start, week.end, include_month=False),
                font=fonts.sans_bold,
                size=21,
                fill=palette.graphite,
                slot="bar_axis",
                anchor="ms",
            )
            p.text(
                (center_x, 782),
                plural_days(week.days),
                font=fonts.regular,
                size=17,
                fill=palette.muted,
                slot="bar_axis_date",
                anchor="ms",
            )


def _draw_section_card(
    p: _Painter,
    section: SectionDigestData,
    *,
    is_emergency: bool,
    x0: int,
    x1: int,
    palette: DigestPalette,
    fonts: DigestFonts,
) -> None:
    background = palette.warm_bg if is_emergency else palette.chip_bg
    border = palette.warm_border if is_emergency else palette.chip_border
    p.draw.rounded_rectangle(
        (x0, 806, x1, 1054), radius=24, fill=background, outline=border, width=2
    )
    inner_left = x0 + 24
    inner_right = x1 - 24
    accent = palette.warm_text if is_emergency else palette.graphite
    dot_fill = palette.orange if is_emergency else palette.graphite
    p.draw.ellipse((inner_left, 832, inner_left + 14, 846), fill=dot_fill)
    label = (
        msg("stats_digest.card.section.emergency")
        if is_emergency
        else msg("stats_digest.card.section.planned")
    )
    p.text(
        (inner_left + 24, 848),
        label,
        font=fonts.sans_bold,
        size=23,
        fill=accent,
        slot="section_label",
    )
    number_right = p.text(
        (inner_left, 912),
        format_decimal(section.avg_hours_per_house),
        font=fonts.bold,
        size=50,
        fill=palette.graphite,
        slot="section_avg",
        max_width=190,
        min_size=34,
    )
    p.text(
        (number_right + 8, 910),
        msg("stats_digest.card.section.unit"),
        font=fonts.semibold,
        size=23,
        fill=palette.body,
        slot="section_unit",
    )
    p.text(
        (inner_left, 940),
        msg("stats_digest.card.section.avg_caption"),
        font=fonts.regular,
        size=18,
        fill=palette.muted,
        slot="section_caption",
        max_width=inner_right - inner_left,
        min_size=13,
    )
    p.draw.line((inner_left, 956, inner_right, 956), fill=palette.divider, width=2)
    p.text(
        (inner_left, 990),
        plural_events(section.events_count),
        font=fonts.semibold,
        size=20,
        fill=palette.graphite,
        slot="section_events",
        max_width=190,
        min_size=15,
    )
    p.text(
        (inner_right, 990),
        plural_houses(section.unique_houses),
        font=fonts.semibold,
        size=20,
        fill=palette.graphite,
        slot="section_houses",
        anchor="rs",
        max_width=200,
        min_size=15,
    )
    p.text(
        (inner_left, 1026),
        msg(
            "stats_digest.card.section.community_pct",
            pct=format_pct(section.affected_pct),
        ),
        font=fonts.semibold,
        size=20,
        fill=palette.graphite,
        slot="section_pct",
        max_width=195,
        min_size=15,
    )
    peak_text = (
        msg("stats_digest.card.section.peak", date=day_month_label(section.peak_day))
        if section.peak_day is not None
        else msg("stats_digest.card.section.peak_none")
    )
    p.text(
        (inner_right, 1026),
        peak_text,
        font=fonts.regular,
        size=19,
        fill=palette.body,
        slot="section_peak",
        anchor="rs",
        max_width=190,
        min_size=14,
    )


def _draw_sections(
    p: _Painter, data: DigestData, spec: StatsDigestCardSpec, left: int, right: int
) -> None:
    gap = 24
    half = (right - left - gap) // 2
    _draw_section_card(
        p,
        data.emergency,
        is_emergency=True,
        x0=left,
        x1=left + half,
        palette=spec.palette,
        fonts=spec.fonts,
    )
    _draw_section_card(
        p,
        data.planned,
        is_emergency=False,
        x0=left + half + gap,
        x1=right,
        palette=spec.palette,
        fonts=spec.fonts,
    )


def _draw_okrugs(
    p: _Painter, data: DigestData, spec: StatsDigestCardSpec, left: int, right: int
) -> None:
    palette = spec.palette
    fonts = spec.fonts
    top_okrugs = data.okrugs[:3]
    if not top_okrugs:
        return
    p.text(
        (left, 1092),
        msg("stats_digest.card.okrugs.title"),
        font=fonts.bold,
        size=28,
        fill=palette.graphite,
        slot="okrugs_title",
        max_width=480,
        min_size=20,
    )
    p.text(
        (right, 1092),
        msg("stats_digest.card.okrugs.caption"),
        font=fonts.regular,
        size=18,
        fill=palette.muted,
        slot="okrugs_caption",
        anchor="rs",
        max_width=420,
        min_size=14,
    )
    max_average = max(okrug.avg_hours_per_house for okrug in top_okrugs) or 1.0
    tints = (0.0, 0.38, 0.68)
    for index, okrug in enumerate(top_okrugs):
        top = 1110 + index * 44
        value_text = msg(
            "stats_digest.card.okrugs.value", value=format_decimal(okrug.avg_hours_per_house)
        )
        value_width = p.length(value_text, font=fonts.bold, size=24)
        p.text(
            (left, top + 25),
            okrug.name,
            font=fonts.semibold,
            size=22,
            fill=palette.graphite,
            slot="okrug_name",
            max_width=(right - left) - value_width - 28,
            min_size=15,
        )
        p.text(
            (right, top + 25),
            value_text,
            font=fonts.bold,
            size=24,
            fill=palette.graphite,
            slot="okrug_value",
            anchor="rs",
        )
        p.draw.rounded_rectangle(
            (left, top + 32, right, top + 39), radius=4, fill=palette.dial_track
        )
        fill_width = max(12, int(round((right - left) * okrug.avg_hours_per_house / max_average)))
        p.draw.rounded_rectangle(
            (left, top + 32, left + fill_width, top + 39),
            radius=4,
            fill=_mix(palette.orange, palette.card, tints[index]),
        )


def _draw_footer(
    p: _Painter, data: DigestData, spec: StatsDigestCardSpec, left: int, right: int
) -> None:
    palette = spec.palette
    fonts = spec.fonts
    p.draw.line((left, 1258, right, 1258), fill=palette.divider, width=2)
    p.text(
        (left, 1284),
        msg("stats_digest.card.footer.source"),
        font=fonts.regular,
        size=17,
        fill=palette.muted,
        slot="footer_source",
        max_width=430,
        min_size=13,
    )
    url_text = _display_url(spec.qr_url)
    if url_text:
        p.text(
            (right, 1284),
            url_text,
            font=fonts.semibold,
            size=17,
            fill=palette.graphite,
            slot="footer_url",
            anchor="rs",
            max_width=460,
            min_size=13,
        )
    p.text(
        (left, 1308),
        msg(
            "stats_digest.card.footer.meta",
            period=_capitalized(period_label(data.kind, data.period)),
            covered=data.covered_days,
            expected=data.expected_days,
        ),
        font=fonts.regular,
        size=17,
        fill=palette.muted,
        slot="footer_meta",
        max_width=right - left,
        min_size=13,
    )


def _render_card(
    data: DigestData, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    image = Image.new("RGB", (spec.width, spec.height), spec.palette.canvas)
    p = _Painter(image, spec)
    left = 76
    right = spec.width - 76
    p.draw.rounded_rectangle(
        (24, 24, spec.width - 24, spec.height - 24),
        radius=40,
        fill=spec.palette.card,
        outline=spec.palette.card_border,
        width=2,
    )
    _draw_header(p, data, spec, left, right)
    _draw_hero(p, data, spec, left, right)
    _draw_bars(p, data, spec, left, right)
    _draw_sections(p, data, spec, left, right)
    _draw_okrugs(p, data, spec, left, right)
    _draw_footer(p, data, spec, left, right)
    return image, tuple(p.boxes)


def render_stats_digest(
    kind: StatsKind,
    period: str,
    payload: Mapping[str, Any],
    *,
    spec: StatsDigestCardSpec | None = None,
) -> Image.Image:
    """Render the deterministic 1080x1350 RGB digest card as a PIL image.

    Raises :class:`ValueError` for partial or invalid payloads.
    """
    data = extract_digest_data(kind, period, payload)
    image, _boxes = _render_card(data, spec or StatsDigestCardSpec.from_design())
    return image


def render_stats_digest_png(
    kind: StatsKind,
    period: str,
    payload: Mapping[str, Any],
    *,
    spec: StatsDigestCardSpec | None = None,
) -> bytes:
    """Render the digest card as deterministic PNG bytes (1080x1350, RGB)."""
    image = render_stats_digest(kind, period, payload, spec=spec)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def layout_stats_digest(
    kind: StatsKind,
    period: str,
    payload: Mapping[str, Any],
    *,
    spec: StatsDigestCardSpec | None = None,
) -> tuple[DigestTextBox, ...]:
    """Return the drawn text boxes (for layout/clipping tests); renders the card."""
    data = extract_digest_data(kind, period, payload)
    _image, boxes = _render_card(data, spec or StatsDigestCardSpec.from_design())
    return boxes


# ---------------------------------------------------------------------------
# Borderless 4-card weekly Telegram series (Variant C2, parameterized themes)
# ---------------------------------------------------------------------------

WEEKLY_MARGIN_X = 48
WEEKLY_CONTENT_WIDTH = CARD_WIDTH - WEEKLY_MARGIN_X * 2  # 984 px
BULB_SVG_PATH = DESIGN_DIR / "assets" / "etalon-bulb-path.svg"

_SVG_TOKEN_RE = re.compile(r"[MLQZ]|-?\d+(?:\.\d+)?")
_SVG_VIEWBOX_RE = re.compile(r'viewBox="([^"]+)"')
_SVG_PATH_D_RE = re.compile(r'<path[^>]*\sd="([^"]+)"')

_BULB_PATH_CACHE: dict[
    Path, tuple[tuple[float, float, float, float], list[list[tuple[float, float]]]]
] = {}


def _parse_bulb_svg(
    svg_path: Path,
) -> tuple[tuple[float, float, float, float], list[list[tuple[float, float]]]]:
    """Parse ``M/L/Q/Z`` subpaths and ``viewBox`` from the etalon bulb SVG."""
    cached = _BULB_PATH_CACHE.get(svg_path)
    if cached is not None:
        return cached
    raw = svg_path.read_text(encoding="utf-8")
    vb_match = _SVG_VIEWBOX_RE.search(raw)
    if vb_match is None:
        raise ValueError(f"SVG missing viewBox: {svg_path}")
    vx, vy, vw, vh = (float(part) for part in vb_match.group(1).split())
    d_match = _SVG_PATH_D_RE.search(raw)
    if d_match is None:
        raise ValueError(f"SVG missing path data: {svg_path}")
    tokens = _SVG_TOKEN_RE.findall(d_match.group(1))
    subpaths: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    cx, cy = 0.0, 0.0
    idx = 0
    cmd = ""
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in ("M", "L", "Q", "Z"):
            cmd = tok
            idx += 1
            if cmd == "Z":
                if len(current) >= 3:
                    subpaths.append(current)
                current = []
            continue
        if cmd == "M":
            if len(current) >= 3:
                subpaths.append(current)
            x, y = float(tok), float(tokens[idx + 1])
            current = [(x, y)]
            cx, cy = x, y
            idx += 2
            cmd = "L"
        elif cmd == "L":
            x, y = float(tok), float(tokens[idx + 1])
            if not current or math.hypot(x - cx, y - cy) > 1e-4:
                current.append((x, y))
            cx, cy = x, y
            idx += 2
        elif cmd == "Q":
            x1, y1 = float(tok), float(tokens[idx + 1])
            x2, y2 = float(tokens[idx + 2]), float(tokens[idx + 3])
            steps = 12
            for step in range(1, steps + 1):
                t = step / steps
                inv = 1.0 - t
                px = inv * inv * cx + 2.0 * inv * t * x1 + t * t * x2
                py = inv * inv * cy + 2.0 * inv * t * y1 + t * t * y2
                current.append((px, py))
            cx, cy = x2, y2
            idx += 4
        else:
            raise ValueError(f"unsupported SVG path command {cmd!r} in {svg_path}")
    if len(current) >= 3:
        subpaths.append(current)
    parsed = ((vx, vy, vw, vh), subpaths)
    _BULB_PATH_CACHE[svg_path] = parsed
    return parsed


def _render_bulb_silhouette(
    height_px: int,
    color: tuple[int, int, int],
    *,
    svg_path: Path = BULB_SVG_PATH,
) -> Image.Image:
    """Rasterize the backgroundless bulb silhouette in pure Pillow (4x AA)."""
    (vx, vy, vw, vh), subpaths = _parse_bulb_svg(svg_path)
    width_px = max(1, int(round(height_px * vw / vh)))
    ss = 4
    sw, sh = width_px * ss, height_px * ss
    scale_x = sw / vw
    scale_y = sh / vh
    # Even-odd fill via XOR across closed subpaths (2 subpaths: bulb + base).
    mask = Image.new("L", (sw, sh), 0)
    for points in subpaths:
        layer = Image.new("L", (sw, sh), 0)
        scaled = [((px - vx) * scale_x, (py - vy) * scale_y) for px, py in points]
        ImageDraw.Draw(layer).polygon(scaled, fill=255)
        mask = ImageChops.logical_xor(mask.convert("1"), layer.convert("1")).convert("L")
    alpha = mask.resize((width_px, height_px), Image.Resampling.LANCZOS)
    icon = Image.new("RGBA", (width_px, height_px), (*color, 0))
    icon.putalpha(alpha)
    return icon


@dataclass(frozen=True)
class HeatmapCellStyle:
    """Fill, optional outline and text color for one heatmap tier."""

    fill: tuple[int, int, int]
    outline: tuple[int, int, int] | None
    text: tuple[int, int, int]


@dataclass(frozen=True)
class WeeklyCardTheme:
    """Palette for the borderless 4-card weekly series (dark TG / light FB)."""

    name: str
    bg: tuple[int, int, int]
    divider: tuple[int, int, int]
    text_primary: tuple[int, int, int]
    text_secondary: tuple[int, int, int]
    text_muted: tuple[int, int, int]
    brand_orange: tuple[int, int, int]
    accent_num: tuple[int, int, int]
    brand_sk: tuple[int, int, int]
    bar_off: tuple[int, int, int]
    bar_off_outline: tuple[int, int, int]
    bar_on: tuple[int, int, int]
    planned_accent: tuple[int, int, int]
    hm_zero: HeatmapCellStyle
    hm_t1: HeatmapCellStyle  # <= 4h
    hm_t2: HeatmapCellStyle  # <= 8h
    hm_t3: HeatmapCellStyle  # <= 12h
    hm_t4: HeatmapCellStyle  # > 12h
    hm_missing: HeatmapCellStyle


THEME_DARK_TG = WeeklyCardTheme(
    name="dark_tg",
    bg=(30, 41, 59),  # #1E293B
    divider=(51, 65, 85),  # #334155
    text_primary=(248, 250, 252),  # #F8FAFC
    text_secondary=(203, 213, 225),  # #CBD5E1
    text_muted=(148, 163, 184),  # #94A3B8
    brand_orange=(238, 114, 33),  # #EE7221
    accent_num=(255, 138, 61),  # #FF8A3D
    brand_sk=(248, 250, 252),  # #F8FAFC
    bar_off=(11, 18, 32),  # #0B1220
    bar_off_outline=(71, 85, 105),  # #475569
    bar_on=(238, 114, 33),  # #EE7221
    planned_accent=(148, 163, 184),  # #94A3B8
    hm_zero=HeatmapCellStyle(fill=(61, 38, 20), outline=(238, 114, 33), text=(255, 179, 123)),
    hm_t1=HeatmapCellStyle(fill=(58, 73, 96), outline=(79, 98, 125), text=(248, 250, 252)),
    hm_t2=HeatmapCellStyle(fill=(40, 53, 74), outline=(60, 77, 102), text=(241, 245, 249)),
    hm_t3=HeatmapCellStyle(fill=(22, 32, 51), outline=(51, 65, 85), text=(248, 250, 252)),
    hm_t4=HeatmapCellStyle(fill=(9, 15, 28), outline=(100, 116, 139), text=(255, 255, 255)),
    hm_missing=HeatmapCellStyle(fill=(38, 51, 70), outline=(51, 65, 85), text=(100, 116, 139)),
)

THEME_LIGHT_FB = WeeklyCardTheme(
    name="light_fb",
    bg=(246, 242, 234),  # #F6F2EA
    divider=(220, 212, 197),  # #DCD4C5
    text_primary=(30, 41, 59),  # #1E293B
    text_secondary=(71, 85, 105),  # #475569
    text_muted=(100, 116, 139),  # #64748B
    brand_orange=(238, 114, 33),  # #EE7221
    accent_num=(194, 77, 13),  # #C24D0D
    brand_sk=(30, 41, 59),  # #1E293B
    bar_off=(30, 41, 59),  # #1E293B
    bar_off_outline=(30, 41, 59),  # #1E293B
    bar_on=(238, 114, 33),  # #EE7221
    planned_accent=(100, 116, 139),  # #64748B
    hm_zero=HeatmapCellStyle(fill=(255, 240, 224), outline=(238, 114, 33), text=(194, 77, 13)),
    hm_t1=HeatmapCellStyle(fill=(226, 232, 240), outline=(203, 213, 225), text=(30, 41, 59)),
    hm_t2=HeatmapCellStyle(fill=(148, 163, 184), outline=(100, 116, 139), text=(15, 23, 42)),
    hm_t3=HeatmapCellStyle(fill=(71, 85, 105), outline=(51, 65, 85), text=(248, 250, 252)),
    hm_t4=HeatmapCellStyle(fill=(30, 41, 59), outline=(15, 23, 42), text=(255, 255, 255)),
    hm_missing=HeatmapCellStyle(
        fill=(235, 230, 220), outline=(220, 212, 197), text=(100, 116, 139)
    ),
)


def _hm_tier(hours: float | None, theme: WeeklyCardTheme) -> HeatmapCellStyle:
    if hours is None:
        return theme.hm_missing
    if hours <= 0.0:
        return theme.hm_zero
    if hours <= 4.0:
        return theme.hm_t1
    if hours <= 8.0:
        return theme.hm_t2
    if hours <= 12.0:
        return theme.hm_t3
    return theme.hm_t4


def _draw_brand_lockup(
    p: _Painter,
    *,
    right_x: int,
    center_y: int,
    theme: WeeklyCardTheme,
    font_size: int = 36,
    bulb_height: int = 40,
) -> int:
    """Draw ``SvitloSk`` + backgroundless bulb silhouette aligned to ``right_x``."""
    bulb = _render_bulb_silhouette(bulb_height, theme.brand_orange)
    bulb_x = right_x - bulb.width
    bulb_y = center_y - bulb.height // 2
    p.image.paste(bulb, (bulb_x, bulb_y), bulb)
    gap = 10
    sk_w = p.length("Sk", font=p.spec.fonts.black, size=font_size)
    svitlo_w = p.length("Svitlo", font=p.spec.fonts.black, size=font_size)
    sk_x = bulb_x - gap - sk_w
    svitlo_x = sk_x - svitlo_w
    baseline_y = center_y + font_size // 3
    p.text(
        (svitlo_x, baseline_y),
        "Svitlo",
        font=p.spec.fonts.black,
        size=font_size,
        fill=theme.brand_orange,
        slot="brand_svitlo",
    )
    p.text(
        (sk_x, baseline_y),
        "Sk",
        font=p.spec.fonts.black,
        size=font_size,
        fill=theme.brand_sk,
        slot="brand_sk",
    )
    return svitlo_x


def _draw_weekly_footer(
    p: _Painter,
    *,
    y: int,
    index: int,
    total: int,
    theme: WeeklyCardTheme,
) -> None:
    left = WEEKLY_MARGIN_X
    right = p.spec.width - WEEKLY_MARGIN_X
    p.draw.line((left, y, right, y), fill=theme.divider, width=2)
    baseline = y + 40
    p.text(
        (left, baseline),
        msg("stats_digest.card.weekly_series.footer_source"),
        font=p.spec.fonts.regular,
        size=24,
        fill=theme.text_muted,
        slot="footer_source",
    )
    counter = msg("stats_digest.card.weekly_series.series_counter", index=index, total=total)
    p.text(
        (right, baseline),
        counter,
        font=p.spec.fonts.bold,
        size=24,
        fill=theme.text_muted,
        slot="series_counter",
        anchor="rs",
    )


def _draw_compact_header(
    p: _Painter,
    *,
    eyebrow: str,
    period_text: str,
    theme: WeeklyCardTheme,
) -> int:
    left = WEEKLY_MARGIN_X
    right = p.spec.width - WEEKLY_MARGIN_X
    p.text(
        (left, 72),
        eyebrow,
        font=p.spec.fonts.sans_bold,
        size=26,
        fill=theme.brand_orange,
        slot="eyebrow",
        max_width=690,
        min_size=22,
    )
    _draw_brand_lockup(p, right_x=right, center_y=64, theme=theme, font_size=34, bulb_height=38)
    p.text(
        (left, 122),
        period_text,
        font=p.spec.fonts.bold,
        size=34,
        fill=theme.text_primary,
        slot="period",
        max_width=WEEKLY_CONTENT_WIDTH,
        min_size=24,
    )
    p.draw.line((left, 148, right, 148), fill=theme.divider, width=2)
    return 148


def _draw_duration_run(
    p: _Painter,
    *,
    x: int,
    baseline_y: int,
    hours: float,
    num_size: int,
    unit_size: int,
    num_color: tuple[int, int, int],
    unit_color: tuple[int, int, int],
    slot_prefix: str,
) -> int:
    """Draw ``H год M хв`` / ``H год`` / ``M хв`` with large numerals and smaller units."""
    whole_h, mins = duration_parts(hours)
    unit_h = msg("stats_digest.duration.unit_hours")
    unit_m = msg("stats_digest.duration.unit_minutes")
    parts: list[tuple[str, str, int, tuple[int, int, int]]] = []
    if whole_h > 0:
        parts.append((str(whole_h), p.spec.fonts.black, num_size, num_color))
        parts.append((unit_h, p.spec.fonts.bold, unit_size, unit_color))
    if mins > 0 or whole_h == 0:
        parts.append((str(mins), p.spec.fonts.black, num_size, num_color))
        parts.append((unit_m, p.spec.fonts.bold, unit_size, unit_color))
    cursor = x
    gap_num_unit = 8 if num_size >= 70 else 6
    gap_pair = 16 if num_size >= 70 else 12
    for idx, (token, font_name, fsize, color) in enumerate(parts):
        cursor = p.text(
            (cursor, baseline_y),
            token,
            font=font_name,
            size=fsize,
            fill=color,
            slot=f"{slot_prefix}_{idx}",
        )
        if idx + 1 < len(parts):
            cursor += gap_num_unit if idx % 2 == 0 else gap_pair
    return cursor


def _draw_two_color_bar(
    p: _Painter,
    *,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    off_fraction: float,
    radius: int,
    theme: WeeklyCardTheme,
    outline_width: int = 2,
) -> int:
    """Draw a two-color horizontal bar (dark=off left, orange=on right).

    Returns the pixel x coordinate separating the dark and orange segments.
    """
    frac = min(1.0, max(0.0, off_fraction))
    width = x1 - x0
    split_x = x0 + int(round(width * frac))
    # Full bar background in orange ("light on").
    p.draw.rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=theme.bar_on)
    if frac >= 0.999:
        p.draw.rounded_rectangle(
            (x0, y0, x1, y1),
            radius=radius,
            fill=theme.bar_off,
            outline=theme.bar_off_outline,
            width=outline_width,
        )
        return x1
    if frac > 0.001:
        end_x = max(x0 + radius * 2 if width >= radius * 2 else x1, split_x)
        end_x = min(x1, end_x)
        # Draw left dark segment with square right seam if orange remains.
        p.draw.rounded_rectangle(
            (x0, y0, end_x, y1),
            radius=radius,
            fill=theme.bar_off,
            outline=theme.bar_off_outline,
            width=outline_width,
        )
        if end_x > x0 + radius and x1 - end_x > 2:
            p.draw.rectangle((end_x - radius, y0, end_x, y1), fill=theme.bar_off)
            p.draw.line(
                (end_x - radius, y0, end_x, y0), fill=theme.bar_off_outline, width=outline_width
            )
            p.draw.line(
                (end_x - radius, y1, end_x, y1), fill=theme.bar_off_outline, width=outline_width
            )
        # Thin seam divider for crisp separation on dark canvas.
        p.draw.line((end_x, y0 - 1, end_x, y1 + 1), fill=theme.bg, width=3)
        return end_x
    return x0


def _render_weekly_summary(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    height = 676
    image = Image.new("RGB", (spec.width, height), theme.bg)
    p = _Painter(image, spec)
    left = WEEKLY_MARGIN_X
    right = spec.width - WEEKLY_MARGIN_X
    base = "stats_digest.card.weekly_series"

    # Full cover header.
    p.text(
        (left, 82),
        msg(f"{base}.summary_eyebrow"),
        font=spec.fonts.sans_bold,
        size=28,
        fill=theme.brand_orange,
        slot="eyebrow",
        max_width=690,
        min_size=24,
    )
    _draw_brand_lockup(p, right_x=right, center_y=72, theme=theme, font_size=38, bulb_height=42)
    p.text(
        (left, 162),
        period_label("weekly", data.period),
        font=spec.fonts.bold,
        size=60,
        fill=theme.text_primary,
        slot="period",
        max_width=WEEKLY_CONTENT_WIDTH,
        min_size=40,
    )
    p.text(
        (left, 212),
        msg(f"{base}.community_full"),
        font=spec.fonts.regular,
        size=28,
        fill=theme.text_secondary,
        slot="community",
        max_width=WEEKLY_CONTENT_WIDTH,
        min_size=24,
    )
    p.draw.line((left, 246, right, 246), fill=theme.divider, width=2)

    # Hero block.
    p.text(
        (left, 298),
        msg(f"{base}.summary_lead"),
        font=spec.fonts.sans_bold,
        size=32,
        fill=theme.text_primary,
        slot="summary_lead",
        max_width=WEEKLY_CONTENT_WIDTH,
        min_size=26,
    )
    p.text(
        (left, 338),
        msg(f"{base}.summary_footnote"),
        font=spec.fonts.regular,
        size=26,
        fill=theme.text_muted,
        slot="summary_footnote",
        max_width=WEEKLY_CONTENT_WIDTH,
        min_size=24,
    )

    col_split = left + 530
    _draw_duration_run(
        p,
        x=left,
        baseline_y=446,
        hours=data.avg_daily_hours,
        num_size=90,
        unit_size=38,
        num_color=theme.text_primary,
        unit_color=theme.text_secondary,
        slot_prefix="hero_daily",
    )
    p.text(
        (left, 492),
        msg(f"{base}.per_day"),
        font=spec.fonts.semibold,
        size=28,
        fill=theme.text_muted,
        slot="per_day",
    )
    p.draw.line((col_split, 378, col_split, 498), fill=theme.divider, width=2)

    _draw_duration_run(
        p,
        x=col_split + 42,
        baseline_y=446,
        hours=data.avg_hours_per_house,
        num_size=62,
        unit_size=32,
        num_color=theme.text_primary,
        unit_color=theme.text_secondary,
        slot_prefix="hero_week",
    )
    p.text(
        (col_split + 42, 492),
        msg(f"{base}.per_week"),
        font=spec.fonts.semibold,
        size=28,
        fill=theme.text_muted,
        slot="per_week",
    )

    # 24-hour two-color bar.
    off_frac = min(1.0, max(0.0, data.avg_daily_hours / 24.0))
    off_pct = min(100, max(0, round(off_frac * 100.0)))
    on_pct = 100 - off_pct
    light_hours = max(0.0, 24.0 - data.avg_daily_hours)
    bar_y0, bar_y1 = 528, 558
    _draw_two_color_bar(
        p,
        x0=left,
        y0=bar_y0,
        x1=right,
        y1=bar_y1,
        off_fraction=off_frac,
        radius=15,
        theme=theme,
        outline_width=2,
    )
    # Legend dots + labels.
    dot_y = 588
    p.draw.ellipse(
        (left, dot_y - 8, left + 16, dot_y + 8),
        fill=theme.bar_off,
        outline=theme.bar_off_outline,
        width=2,
    )
    p.text(
        (left + 26, dot_y + 9),
        msg(f"{base}.bar_off", pct=off_pct),
        font=spec.fonts.semibold,
        size=26,
        fill=theme.text_secondary,
        slot="bar_off",
    )
    on_label = msg(f"{base}.bar_on", pct=on_pct, duration=format_duration_uk(light_hours))
    on_w = p.length(on_label, font=spec.fonts.semibold, size=26)
    on_dot_x = right - on_w - 26
    p.draw.ellipse((on_dot_x, dot_y - 8, on_dot_x + 16, dot_y + 8), fill=theme.bar_on)
    p.text(
        (right, dot_y + 9),
        on_label,
        font=spec.fonts.semibold,
        size=26,
        fill=theme.accent_num,
        slot="bar_on",
        anchor="rs",
    )

    _draw_weekly_footer(p, y=620, index=1, total=4, theme=theme)
    return image, tuple(p.boxes)


def _render_weekly_gpv(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    height = 1136
    image = Image.new("RGB", (spec.width, height), theme.bg)
    p = _Painter(image, spec)
    left = WEEKLY_MARGIN_X
    right = spec.width - WEEKLY_MARGIN_X
    base = "stats_digest.card.weekly_series"

    header_bottom = _draw_compact_header(
        p,
        eyebrow=msg(f"{base}.gpv_eyebrow"),
        period_text=period_label("weekly", data.period),
        theme=theme,
    )

    # Column geometry within 984 px:
    # subqueue (112) + gap (8) + 7 days (7*84 + 6*6 = 624) + gap (16) + week (224) = 984
    sq_w = 112
    day_w = 84
    day_gap = 6
    days_x0 = left + sq_w + 8
    week_x0 = days_x0 + 7 * day_w + 6 * day_gap + 16
    week_w = right - week_x0

    hdr_y = header_bottom + 42
    p.text(
        (left + sq_w // 2, hdr_y),
        msg(f"{base}.gpv_col_subqueue"),
        font=spec.fonts.semibold,
        size=24,
        fill=theme.text_muted,
        slot="gpv_hdr_sq",
        anchor="ms",
    )
    for col_idx, day_item in enumerate(data.gpv_days[:7]):
        cx = days_x0 + col_idx * (day_w + day_gap) + day_w // 2
        p.text(
            (cx, hdr_y - 4),
            weekday_label(day_item.day),
            font=spec.fonts.bold,
            size=24,
            fill=theme.text_primary,
            slot=f"gpv_wd_{col_idx}",
            anchor="ms",
        )
        p.text(
            (cx, hdr_y + 22),
            day_item.day.strftime("%d.%m"),
            font=spec.fonts.regular,
            size=20,
            fill=theme.text_muted,
            slot=f"gpv_dt_{col_idx}",
            anchor="ms",
        )
    p.text(
        (week_x0 + week_w // 2, hdr_y),
        msg(f"{base}.gpv_col_week"),
        font=spec.fonts.semibold,
        size=24,
        fill=theme.text_muted,
        slot="gpv_hdr_week",
        anchor="ms",
    )

    row_y0 = hdr_y + 38
    row_h = 54
    row_gap = 6
    totals = data.gpv_total_hours_by_subqueue or {}
    for row_idx, sq in enumerate(SUBQUEUE_ORDER):
        y0 = row_y0 + row_idx * (row_h + row_gap)
        y1 = y0 + row_h
        mid_y = (y0 + y1) // 2
        p.text(
            (left + sq_w // 2, mid_y + 9),
            sq,
            font=spec.fonts.black,
            size=26,
            fill=theme.text_primary,
            slot=f"gpv_sq_{sq}",
            anchor="ms",
        )
        for col_idx, day_item in enumerate(data.gpv_days[:7]):
            cx0 = days_x0 + col_idx * (day_w + day_gap)
            cx1 = cx0 + day_w
            val: float | None = None
            if day_item.hours_by_subqueue is not None and sq in day_item.hours_by_subqueue:
                val = day_item.hours_by_subqueue[sq]
            cell = _hm_tier(val, theme)
            p.draw.rounded_rectangle(
                (cx0, y0, cx1, y1),
                radius=8,
                fill=cell.fill,
                outline=cell.outline,
                width=2 if val == 0 else 1,
            )
            label = msg("stats_digest.day.none") if val is None else format_compact_hours(val)
            p.text(
                ((cx0 + cx1) // 2, mid_y + 9),
                label,
                font=spec.fonts.bold,
                size=24,
                fill=cell.text,
                slot=f"gpv_cell_{sq}_{col_idx}",
                anchor="ms",
            )
        week_val = totals.get(sq)
        if week_val is None:
            week_label = msg("stats_digest.day.none")
            week_frac = 0.0
        else:
            week_label = msg(f"{base}.gpv_week_hours", hours=format_compact_hours(week_val))
            week_frac = min(1.0, max(0.0, week_val / 168.0))
        p.text(
            (right, y0 + 25),
            week_label,
            font=spec.fonts.bold,
            size=24,
            fill=theme.text_primary,
            slot=f"gpv_sum_{sq}",
            anchor="rs",
        )
        _draw_two_color_bar(
            p,
            x0=week_x0,
            y0=y0 + 34,
            x1=right,
            y1=y0 + 48,
            off_fraction=week_frac,
            radius=7,
            theme=theme,
            outline_width=1,
        )

    # Legend below matrix.
    leg_y = row_y0 + len(SUBQUEUE_ORDER) * (row_h + row_gap) + 18
    p.draw.line((left, leg_y, right, leg_y), fill=theme.divider, width=2)
    swatch_y = leg_y + 20
    swatch_items = (
        (theme.hm_zero, msg(f"{base}.gpv_legend_0")),
        (theme.hm_t1, msg(f"{base}.gpv_legend_1")),
        (theme.hm_t2, msg(f"{base}.gpv_legend_2")),
        (theme.hm_t3, msg(f"{base}.gpv_legend_3")),
        (theme.hm_t4, msg(f"{base}.gpv_legend_4")),
    )
    cursor = left
    for idx, (cell, text) in enumerate(swatch_items):
        p.draw.rounded_rectangle(
            (cursor, swatch_y, cursor + 28, swatch_y + 24),
            radius=5,
            fill=cell.fill,
            outline=cell.outline,
            width=2 if idx == 0 else 1,
        )
        cursor = p.text(
            (cursor + 36, swatch_y + 21),
            text,
            font=spec.fonts.regular,
            size=24,
            fill=theme.text_secondary,
            slot=f"gpv_leg_{idx}",
        )
        cursor += 28

    p.text(
        (left, swatch_y + 56),
        msg(f"{base}.gpv_legend_bar"),
        font=spec.fonts.regular,
        size=24,
        fill=theme.text_muted,
        slot="gpv_leg_bar",
        max_width=WEEKLY_CONTENT_WIDTH,
        min_size=22,
    )

    _draw_weekly_footer(p, y=1080, index=2, total=4, theme=theme)
    return image, tuple(p.boxes)


def _draw_outage_metric_line(
    p: _Painter,
    *,
    x: int,
    baseline_y: int,
    number_text: str,
    word_text: str,
    num_size: int,
    word_size: int,
    theme: WeeklyCardTheme,
    slot_prefix: str,
) -> int:
    cursor = p.text(
        (x, baseline_y),
        number_text,
        font=p.spec.fonts.black,
        size=num_size,
        fill=theme.accent_num,
        slot=f"{slot_prefix}_num",
    )
    return p.text(
        (cursor + 10, baseline_y),
        word_text,
        font=p.spec.fonts.semibold,
        size=word_size,
        fill=theme.text_primary,
        slot=f"{slot_prefix}_word",
    )


def _draw_outage_band(
    p: _Painter,
    *,
    y0: int,
    title: str,
    accent: tuple[int, int, int],
    section: SectionDigestData,
    theme: WeeklyCardTheme,
    slot_prefix: str,
) -> None:
    left = WEEKLY_MARGIN_X
    right = p.spec.width - WEEKLY_MARGIN_X
    base = "stats_digest.card.weekly_series"
    band_h = 224
    # Frameless left vertical accent bar (no boxes, no dots).
    p.draw.rounded_rectangle((left, y0, left + 8, y0 + band_h), radius=4, fill=accent)
    inner_x = left + 30

    p.text(
        (inner_x, y0 + 28),
        title,
        font=p.spec.fonts.sans_bold,
        size=28,
        fill=accent,
        slot=f"{slot_prefix}_title",
        max_width=520,
        min_size=24,
    )
    peak_text = (
        msg(f"{base}.peak_day", date=day_month_label(section.peak_day))
        if section.peak_day is not None
        else msg(f"{base}.peak_day_none")
    )
    p.text(
        (right, y0 + 28),
        peak_text,
        font=p.spec.fonts.regular,
        size=26,
        fill=theme.text_secondary,
        slot=f"{slot_prefix}_peak",
        anchor="rs",
    )

    # Left column: events + settlements.
    _draw_outage_metric_line(
        p,
        x=inner_x,
        baseline_y=y0 + 108,
        number_text=format_int(section.events_count),
        word_text=plural_word("events", section.events_count),
        num_size=62,
        word_size=34,
        theme=theme,
        slot_prefix=f"{slot_prefix}_events",
    )
    _draw_outage_metric_line(
        p,
        x=inner_x,
        baseline_y=y0 + 168,
        number_text=format_int(section.affected_settlements),
        word_text=plural_word("settlements", section.affected_settlements),
        num_size=38,
        word_size=28,
        theme=theme,
        slot_prefix=f"{slot_prefix}_settlements",
    )

    # Right column: houses + community pct, duration + caption.
    right_col_x = left + 520
    houses_end = _draw_outage_metric_line(
        p,
        x=right_col_x,
        baseline_y=y0 + 96,
        number_text=format_int(section.unique_houses),
        word_text=plural_word("houses", section.unique_houses),
        num_size=36,
        word_size=26,
        theme=theme,
        slot_prefix=f"{slot_prefix}_houses",
    )
    p.text(
        (houses_end + 8, y0 + 96),
        f"· {msg(f'{base}.community_pct', pct=format_pct(section.affected_pct))}",
        font=p.spec.fonts.regular,
        size=24,
        fill=theme.text_secondary,
        slot=f"{slot_prefix}_pct",
        max_width=max(80, right - (houses_end + 8)),
        min_size=22,
    )
    _draw_duration_run(
        p,
        x=right_col_x,
        baseline_y=y0 + 168,
        hours=section.avg_hours_per_house,
        num_size=50,
        unit_size=28,
        num_color=theme.text_primary,
        unit_color=theme.text_secondary,
        slot_prefix=f"{slot_prefix}_avg",
    )
    p.text(
        (right_col_x, y0 + 210),
        msg(f"{base}.avg_per_house_week"),
        font=p.spec.fonts.regular,
        size=24,
        fill=theme.text_muted,
        slot=f"{slot_prefix}_avg_cap",
        max_width=right - right_col_x,
        min_size=22,
    )


def _render_weekly_outages(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    height = 772
    image = Image.new("RGB", (spec.width, height), theme.bg)
    p = _Painter(image, spec)
    left = WEEKLY_MARGIN_X
    right = spec.width - WEEKLY_MARGIN_X
    base = "stats_digest.card.weekly_series"

    header_bottom = _draw_compact_header(
        p,
        eyebrow=msg(f"{base}.outages_eyebrow"),
        period_text=period_label("weekly", data.period),
        theme=theme,
    )

    _draw_outage_band(
        p,
        y0=header_bottom + 36,
        title=msg(f"{base}.emergency_title"),
        accent=theme.brand_orange,
        section=data.emergency,
        theme=theme,
        slot_prefix="em",
    )
    mid_div = header_bottom + 292
    p.draw.line((left, mid_div, right, mid_div), fill=theme.divider, width=2)
    _draw_outage_band(
        p,
        y0=mid_div + 32,
        title=msg(f"{base}.planned_title"),
        accent=theme.planned_accent,
        section=data.planned,
        theme=theme,
        slot_prefix="pl",
    )

    _draw_weekly_footer(p, y=716, index=3, total=4, theme=theme)
    return image, tuple(p.boxes)


def _render_weekly_okrugs(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    height = 692
    image = Image.new("RGB", (spec.width, height), theme.bg)
    p = _Painter(image, spec)
    left = WEEKLY_MARGIN_X
    right = spec.width - WEEKLY_MARGIN_X
    base = "stats_digest.card.weekly_series"

    header_bottom = _draw_compact_header(
        p,
        eyebrow=msg(f"{base}.okrugs_eyebrow"),
        period_text=period_label("weekly", data.period),
        theme=theme,
    )

    p.text(
        (left, header_bottom + 46),
        msg(f"{base}.avg_per_house_week"),
        font=spec.fonts.regular,
        size=28,
        fill=theme.text_secondary,
        slot="okrugs_subtitle",
        max_width=700,
        min_size=24,
    )
    p.text(
        (right, header_bottom + 46),
        msg(f"{base}.okrugs_scale"),
        font=spec.fonts.regular,
        size=24,
        fill=theme.text_muted,
        slot="okrugs_scale",
        anchor="rs",
    )

    row_y0 = header_bottom + 104
    row_step = 114
    for idx, okrug in enumerate(data.okrugs[:3]):
        y = row_y0 + idx * row_step
        dur_end = _draw_duration_run(
            p,
            x=left,
            baseline_y=y + 26,
            hours=okrug.avg_hours_per_house,
            num_size=38,
            unit_size=26,
            num_color=theme.text_primary,
            unit_color=theme.text_secondary,
            slot_prefix=f"okrug_dur_{idx}",
        )
        max_name_w = max(200, right - (dur_end + 24))
        p.text(
            (right, y + 26),
            okrug.name,
            font=spec.fonts.semibold,
            size=28,
            fill=theme.text_primary,
            slot=f"okrug_name_{idx}",
            anchor="rs",
            max_width=max_name_w,
            min_size=24,
        )
        frac = min(1.0, max(0.0, okrug.avg_hours_per_house / 168.0))
        _draw_two_color_bar(
            p,
            x0=left,
            y0=y + 42,
            x1=right,
            y1=y + 70,
            off_fraction=frac,
            radius=14,
            theme=theme,
            outline_width=2,
        )

    # Legend below rows.
    leg_y = 584
    p.draw.ellipse(
        (left, leg_y - 8, left + 16, leg_y + 8),
        fill=theme.bar_off,
        outline=theme.bar_off_outline,
        width=2,
    )
    end_off = p.text(
        (left + 26, leg_y + 9),
        msg(f"{base}.legend_off"),
        font=spec.fonts.regular,
        size=24,
        fill=theme.text_secondary,
        slot="legend_off",
    )
    on_dot_x = end_off + 36
    p.draw.ellipse((on_dot_x, leg_y - 8, on_dot_x + 16, leg_y + 8), fill=theme.bar_on)
    p.text(
        (on_dot_x + 26, leg_y + 9),
        msg(f"{base}.legend_on"),
        font=spec.fonts.regular,
        size=24,
        fill=theme.accent_num,
        slot="legend_on",
    )

    _draw_weekly_footer(p, y=636, index=4, total=4, theme=theme)
    return image, tuple(p.boxes)


def _render_weekly_card_data(
    slot: str,
    data: DigestData,
    theme: WeeklyCardTheme,
    spec: StatsDigestCardSpec,
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    if slot == "summary":
        return _render_weekly_summary(data, theme, spec)
    if slot == "gpv":
        return _render_weekly_gpv(data, theme, spec)
    if slot == "outages":
        return _render_weekly_outages(data, theme, spec)
    if slot == "okrugs":
        return _render_weekly_okrugs(data, theme, spec)
    raise ValueError(f"unsupported weekly card slot: {slot!r}")


def render_weekly_card(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_DARK_TG,
    spec: StatsDigestCardSpec | None = None,
) -> Image.Image:
    """Render one borderless weekly card (``summary``/``gpv``/``outages``/``okrugs``)."""
    data = extract_digest_data("weekly", period, payload)
    image, _boxes = _render_weekly_card_data(
        slot, data, theme, spec or StatsDigestCardSpec.from_design()
    )
    return image


def layout_weekly_card(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_DARK_TG,
    spec: StatsDigestCardSpec | None = None,
) -> tuple[DigestTextBox, ...]:
    """Return drawn text bounds for one borderless weekly card (for layout tests)."""
    data = extract_digest_data("weekly", period, payload)
    _image, boxes = _render_weekly_card_data(
        slot, data, theme, spec or StatsDigestCardSpec.from_design()
    )
    return boxes


def render_weekly_card_png(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_DARK_TG,
    spec: StatsDigestCardSpec | None = None,
) -> bytes:
    """Render one borderless weekly card as deterministic RGB PNG bytes."""
    image = render_weekly_card(slot, period, payload, theme=theme, spec=spec)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def render_weekly_series_pngs(
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_DARK_TG,
    spec: StatsDigestCardSpec | None = None,
) -> tuple[tuple[str, bytes], ...]:
    """Render all 4 weekly series cards in canonical order as ``(slot, png)`` pairs."""
    data = extract_digest_data("weekly", period, payload)
    resolved_spec = spec or StatsDigestCardSpec.from_design()
    result: list[tuple[str, bytes]] = []
    for slot in WEEKLY_TELEGRAM_SLOTS:
        image, _boxes = _render_weekly_card_data(slot, data, theme, resolved_spec)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=False)
        result.append((slot, buffer.getvalue()))
    return tuple(result)
