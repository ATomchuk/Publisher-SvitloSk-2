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
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from publisher.graphics.design import DESIGN_DIR, FONT_FILES
from publisher.messages import msg
from publisher.stats_digest_materials import (
    DigestData,
    SectionDigestData,
    StatsKind,
    day_month_label,
    extract_digest_data,
    format_decimal,
    format_int,
    format_pct,
    period_label,
    plural_days,
    plural_events,
    plural_houses,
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
