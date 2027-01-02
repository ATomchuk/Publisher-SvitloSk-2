"""Card-renderer tests for statistical digests (weekly and monthly).

Covers deterministic 1080x1350 RGB Pillow rendering for the real W51 fixture and
a full December 2026 month, 7 GPV day bars vs 4..6 calendar week bars, brand
palette/fonts/URL sourced from design.json, layout bounds (no clipped or
overlapping text), and ValueError for partial/invalid payloads. Nothing here
needs Qt, a browser or the network.

Traceability: REQ-STATS-006, INV-STATS-003.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import hashlib
import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

# Shared schema-valid payload builders (real W51 + full 4/5/6-fragment months).
from test_stats_digest_materials import (
    APP_URL,
    DECEMBER,
    DESIGN,
    ROOT,
    WEEKLY_PERIOD,
    _december_payload,
    _month_payload,
    _november_partial_payload,
    _weekly_payload,
)

from publisher import stats_digest_materials as materials
from publisher.graphics import stats_digest as gfx
from publisher.graphics import stats_digest_facebook as fb_gfx
from publisher.graphics.stats_digest import (
    CARD_HEIGHT,
    CARD_WIDTH,
    DigestTextBox,
    StatsDigestCardSpec,
    layout_stats_digest,
    render_stats_digest,
    render_stats_digest_png,
)

SLOTS = {
    "eyebrow",
    "badge",
    "title",
    "community",
    "hero_value",
    "hero_unit",
    "hero_caption",
    "hero_footnote",
    "hero_total",
    "hero_total_caption",
    "hero_coverage",
    "hero_coverage_caption",
    "bars_title",
    "bars_caption",
    "bar_value",
    "bar_axis",
    "bar_axis_date",
    "section_label",
    "section_avg",
    "section_unit",
    "section_caption",
    "section_events",
    "section_houses",
    "section_pct",
    "section_peak",
    "okrugs_title",
    "okrugs_caption",
    "okrug_name",
    "okrug_value",
    "footer_source",
    "footer_url",
    "footer_meta",
}


def _slot(boxes: tuple[DigestTextBox, ...], slot: str) -> list[str]:
    return [box.text for box in boxes if box.slot == slot]


def _rgb(value: str) -> tuple[int, int, int]:
    text = value.lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def _assert_text_is_safe(boxes: tuple[DigestTextBox, ...]) -> None:
    """Every text run stays inside the card content box and never overlaps another."""
    assert len(boxes) >= 40
    for box in boxes:
        assert box.slot in SLOTS, box
        assert box.text.strip(), box
        assert box.x0 >= 60 and box.x1 <= 1020, box
        assert box.y0 >= 36 and box.y1 <= 1320, box
        assert "…" not in box.text and "..." not in box.text
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            overlap = (
                first.x0 < second.x1
                and second.x0 < first.x1
                and first.y0 < second.y1
                and second.y0 < first.y1
            )
            assert not overlap, (first, second)


def _png_chunks(data: bytes) -> list[bytes]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    position = 8
    chunks: list[bytes] = []
    while position < len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        chunks.append(data[position + 4 : position + 8])
        position += 12 + length
    assert position == len(data), "PNG chunk stream must end exactly at IEND"
    return chunks


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


# ---------------------------------------------------------------------------
# Design wiring: palette, fonts, URL, no browser/Qt/network
# ---------------------------------------------------------------------------


def test_card_spec_reads_brand_palette_fonts_and_url_from_design() -> None:
    spec = StatsDigestCardSpec.from_design()
    assert CARD_WIDTH == 1080 and CARD_HEIGHT == 1350
    assert spec.width == 1080 and spec.height == 1350
    palette_map = DESIGN["palette"]
    assert spec.palette.canvas == _rgb(palette_map["canvas"])
    assert spec.palette.card == _rgb(palette_map["card"])
    assert spec.palette.card_border == _rgb(palette_map["card_border"])
    assert spec.palette.divider == _rgb(palette_map["divider"])
    assert spec.palette.orange == _rgb(palette_map["state_on"])
    assert spec.palette.graphite == _rgb(palette_map["state_off"])
    assert spec.palette.muted == _rgb(palette_map["secondary"])
    assert spec.palette.body == _rgb(palette_map["body_text"])
    assert spec.palette.chip_bg == _rgb(palette_map["chip_bg"])
    assert spec.palette.chip_border == _rgb(palette_map["chip_border"])
    assert spec.palette.warm_bg == _rgb(palette_map["warm_bg"])
    assert spec.palette.warm_border == _rgb(palette_map["warm_border"])
    assert spec.palette.warm_text == _rgb(palette_map["warm_text"])
    assert spec.palette.dial_track == _rgb(palette_map["dial_track"])

    # Font files and directory come from design.json as well.
    assert spec.fonts_dir == ROOT / "design" / "fonts"
    assert spec.fonts.black == "Roboto-Black.ttf"
    assert spec.fonts.bold == "Roboto-Bold.ttf"
    assert spec.fonts.medium == "Roboto-Medium.ttf"
    assert spec.fonts.regular == "OpenSans-Regular.ttf"
    assert spec.fonts.semibold == "OpenSans-SemiBold.ttf"
    assert spec.fonts.sans_bold == "OpenSans-Bold.ttf"
    assert spec.fonts.extra_bold == "OpenSans-ExtraBold.ttf"
    for filename in dataclasses.astuple(spec.fonts):
        assert (spec.fonts_dir / filename).is_file(), filename

    assert spec.qr_url == APP_URL == DESIGN["qr"]["url"]
    assert spec.icon_path is not None and spec.icon_path.is_file()
    assert spec.icon_path.name == DESIGN["qr"]["center_icon"]


def test_digest_modules_do_not_import_qt_browser_or_network() -> None:
    forbidden = {
        "playwright",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "qtpy",
        "selenium",
        "webbrowser",
        "requests",
        "urllib",
        "urllib3",
        "http",
        "socket",
        "subprocess",
    }
    for relative in (
        "src/publisher/stats_digest_materials.py",
        "src/publisher/graphics/stats_digest.py",
        "src/publisher/graphics/stats_digest_facebook.py",
    ):
        roots = _imported_roots(ROOT / relative)
        assert roots.isdisjoint(forbidden), roots & forbidden
        assert "publisher" in roots
    for module in (gfx, fb_gfx, materials):
        assert not hasattr(module, "sync_playwright")
        assert not hasattr(module, "QApplication")
        assert not hasattr(module, "requests")


# ---------------------------------------------------------------------------
# PNG contract: size, mode, determinism, no timestamps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "period", "builder"),
    [
        ("weekly", WEEKLY_PERIOD, _weekly_payload),
        ("monthly", DECEMBER, _december_payload),
    ],
)
def test_card_is_1080x1350_rgb_and_png_is_valid(kind: str, period: str, builder: Any) -> None:
    payload = builder()
    image = render_stats_digest(kind, period, payload)
    assert isinstance(image, Image.Image)
    assert image.size == (1080, 1350) == (CARD_WIDTH, CARD_HEIGHT)
    assert image.mode == "RGB"
    png = render_stats_digest_png(kind, period, payload)
    assert isinstance(png, bytes)
    assert len(png) > 20_000
    with Image.open(io.BytesIO(png)) as decoded:
        assert decoded.format == "PNG"
        assert decoded.size == (1080, 1350)
        assert decoded.mode == "RGB"
        assert decoded.tobytes() == image.tobytes()


@pytest.mark.parametrize(
    ("kind", "period", "builder"),
    [
        ("weekly", WEEKLY_PERIOD, _weekly_payload),
        ("monthly", DECEMBER, _december_payload),
    ],
)
def test_png_bytes_are_deterministic_and_have_no_timestamp_chunks(
    kind: str, period: str, builder: Any
) -> None:
    first = render_stats_digest_png(kind, period, builder())
    second = render_stats_digest_png(kind, period, builder())
    assert first == second
    assert hashlib.sha256(first).hexdigest() == hashlib.sha256(second).hexdigest()
    chunks = _png_chunks(first)
    assert chunks[0] == b"IHDR"
    assert chunks[-1] == b"IEND"
    # No tIME/tEXt/iTXt/zTXt metadata: only image data chunks are allowed.
    assert set(chunks) <= {b"IHDR", b"IDAT", b"IEND"}
    # Rendering the PIL image again after other calls gives the same bytes.
    single = io.BytesIO()
    render_stats_digest(kind, period, builder()).save(single, format="PNG", optimize=False)
    assert single.getvalue() == first


def test_changed_gpv_value_changes_the_weekly_png() -> None:
    payload = _weekly_payload()
    baseline = render_stats_digest_png("weekly", WEEKLY_PERIOD, payload)
    changed = copy.deepcopy(payload)
    changed["gpv"]["days"][3]["avg_outage_hours"] = 12.0
    mutated = render_stats_digest_png("weekly", WEEKLY_PERIOD, changed)
    assert mutated != baseline
    assert render_stats_digest_png("monthly", DECEMBER, _december_payload()) != baseline


# ---------------------------------------------------------------------------
# Weekly card content (real W51 fixture)
# ---------------------------------------------------------------------------


def test_weekly_card_has_hero_seven_gpv_bars_sections_top_okrugs_and_footer() -> None:
    boxes = layout_stats_digest("weekly", WEEKLY_PERIOD, _weekly_payload())

    assert _slot(boxes, "eyebrow") == ["СВІТЛО ЗА ТИЖДЕНЬ"]
    assert _slot(boxes, "badge") == ["7/7 діб"]
    assert _slot(boxes, "title") == ["14–20 грудня 2026"]
    assert _slot(boxes, "community") == ["Старокостянтинівська громада"]

    # Hero: combined average per day = 52,5 / 7 = 7,5.
    assert _slot(boxes, "hero_value") == ["7,5"]
    assert _slot(boxes, "hero_unit") == ["год/добу"]
    assert _slot(boxes, "hero_caption") == ["середньо на зачеплений будинок"]
    assert _slot(boxes, "hero_footnote") == [
        "Разом ГПВ + аварійні + планові, без подвійного підрахунку."
    ]
    assert _slot(boxes, "hero_total") == ["52,5 год"]
    assert _slot(boxes, "hero_total_caption") == ["на будинок за тиждень"]
    assert _slot(boxes, "hero_coverage") == ["100,0 %"]
    assert _slot(boxes, "hero_coverage_caption") == ["будинків зачеплено · 14 884 з 14 884"]

    # Exactly seven GPV day bars for Monday..Sunday of W51.
    assert _slot(boxes, "bars_title") == ["ГПВ за днями"]
    assert _slot(boxes, "bars_caption") == ["середньо на будинок, год/добу"]
    assert _slot(boxes, "bar_value") == [
        "2,8",
        "4,2",
        "10,0",
        "13,3",
        "10,6",
        "4,7",
        "4,7",
    ]
    assert _slot(boxes, "bar_axis") == ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]
    assert _slot(boxes, "bar_axis_date") == [
        "14.12",
        "15.12",
        "16.12",
        "17.12",
        "18.12",
        "19.12",
        "20.12",
    ]

    # Emergency / planned cards.
    assert _slot(boxes, "section_label") == ["АВАРІЙНІ", "ПЛАНОВІ"]
    assert _slot(boxes, "section_avg") == ["3,9", "12,9"]
    assert _slot(boxes, "section_unit") == ["год", "год"]
    assert _slot(boxes, "section_caption") == [
        "середньо на будинок",
        "середньо на будинок",
    ]
    assert _slot(boxes, "section_events") == ["35 подій", "34 події"]
    assert _slot(boxes, "section_houses") == ["4 436 будинків", "2 351 будинок"]
    assert _slot(boxes, "section_pct") == ["29,4 % громади", "15,6 % громади"]
    assert _slot(boxes, "section_peak") == ["пік: 16 грудня", "пік: 19 грудня"]

    # Top-3 okrugs by average hours per affected house.
    assert _slot(boxes, "okrugs_title") == ["Найважчі округи"]
    assert _slot(boxes, "okrugs_caption") == ["середньо на будинок, год"]
    assert _slot(boxes, "okrug_name") == [
        "Радковецький старостинський округ",
        "Великомацевицький старостинський округ",
        "Огіївський старостинський округ",
    ]
    assert _slot(boxes, "okrug_value") == ["66,5 год", "60,6 год", "59,7 год"]

    # Footer: source, period, completeness, design URL.
    assert _slot(boxes, "footer_source") == ["Джерело: аналітика SvitloSk"]
    assert _slot(boxes, "footer_url") == ["realtomchuk-source.github.io/SvitloSk"]
    assert _slot(boxes, "footer_meta") == ["14–20 грудня 2026 · 7/7 діб"]

    _assert_text_is_safe(boxes)


# ---------------------------------------------------------------------------
# Monthly card content (full December 2026)
# ---------------------------------------------------------------------------


def test_monthly_card_has_hero_five_week_bars_and_sections() -> None:
    boxes = layout_stats_digest("monthly", DECEMBER, _december_payload())

    assert _slot(boxes, "eyebrow") == ["СВІТЛО ЗА МІСЯЦЬ"]
    assert _slot(boxes, "badge") == ["31/31 діб"]
    assert _slot(boxes, "title") == ["Грудень 2026"]
    assert _slot(boxes, "community") == ["Старокостянтинівська громада"]

    assert _slot(boxes, "hero_value") == ["7,5"]
    assert _slot(boxes, "hero_unit") == ["год/добу"]
    assert _slot(boxes, "hero_caption") == ["середньо на зачеплений будинок"]
    assert _slot(boxes, "hero_footnote") == [
        "Разом ГПВ + аварійні + планові, без подвійного підрахунку."
    ]
    assert _slot(boxes, "hero_total") == ["232,5 год"]
    assert _slot(boxes, "hero_total_caption") == ["на будинок за місяць"]
    assert _slot(boxes, "hero_coverage") == ["100,0 %"]
    assert _slot(boxes, "hero_coverage_caption") == ["будинків зачеплено · 14 884 з 14 884"]

    # Five calendar fragments: 1–6, 7–13, 14–20, 21–27, 28–31 December.
    assert _slot(boxes, "bars_title") == ["За тижневими фрагментами"]
    assert _slot(boxes, "bars_caption") == ["разом, середньо на будинок, год/добу"]
    assert _slot(boxes, "bar_value") == ["6,8", "8,2", "7,5", "8,8", "5,1"]
    assert _slot(boxes, "bar_axis") == ["1–6", "7–13", "14–20", "21–27", "28–31"]
    assert _slot(boxes, "bar_axis_date") == [
        "6 діб",
        "7 діб",
        "7 діб",
        "7 діб",
        "4 доби",
    ]

    assert _slot(boxes, "section_label") == ["АВАРІЙНІ", "ПЛАНОВІ"]
    assert _slot(boxes, "section_avg") == ["4,2", "12,8"]
    assert _slot(boxes, "section_events") == ["92 події", "88 подій"]
    assert _slot(boxes, "section_houses") == ["5 000 будинків", "3 100 будинків"]
    assert _slot(boxes, "section_pct") == ["33,6 % громади", "20,8 % громади"]
    assert _slot(boxes, "section_peak") == ["пік: 17 грудня", "пік: 19 грудня"]

    assert _slot(boxes, "okrug_name") == [
        "Радковецький старостинський округ",
        "Великомацевицький старостинський округ",
        "Огіївський старостинський округ",
    ]
    assert _slot(boxes, "okrug_value") == ["294,5 год", "268,4 год", "264,4 год"]
    assert _slot(boxes, "footer_source") == ["Джерело: аналітика SvitloSk"]
    assert _slot(boxes, "footer_url") == ["realtomchuk-source.github.io/SvitloSk"]
    assert _slot(boxes, "footer_meta") == ["Грудень 2026 · 31/31 діб"]

    _assert_text_is_safe(boxes)


@pytest.mark.parametrize(
    ("month", "badge", "title", "total", "bar_values", "ranges", "day_labels"),
    [
        (
            "2027-02",
            "28/28 діб",
            "Лютий 2027",
            "210,0 год",
            ["6,1", "7,4", "8,2", "5,3"],
            ["1–7", "8–14", "15–21", "22–28"],
            ["7 діб", "7 діб", "7 діб", "7 діб"],
        ),
        (
            "2027-08",
            "31/31 діб",
            "Серпень 2027",
            "232,5 год",
            ["5,5", "6,8", "7,9", "8,8", "6,9", "5,1"],
            ["1", "2–8", "9–15", "16–22", "23–29", "30–31"],
            ["1 доба", "7 діб", "7 діб", "7 діб", "7 діб", "2 доби"],
        ),
    ],
)
def test_monthly_card_supports_four_and_six_week_bars(
    month: str,
    badge: str,
    title: str,
    total: str,
    bar_values: list[str],
    ranges: list[str],
    day_labels: list[str],
) -> None:
    boxes = layout_stats_digest("monthly", month, _month_payload(month))
    assert _slot(boxes, "badge") == [badge]
    assert _slot(boxes, "title") == [title]
    assert _slot(boxes, "hero_total") == [total]
    assert _slot(boxes, "bar_value") == bar_values
    assert _slot(boxes, "bar_axis") == ranges
    assert _slot(boxes, "bar_axis_date") == day_labels
    assert _slot(boxes, "footer_meta") == [f"{title} · {badge}"]
    _assert_text_is_safe(boxes)


def test_unavailable_gpv_day_is_drawn_as_a_dash_not_zero() -> None:
    payload = _weekly_payload()
    payload["gpv"]["days"][0]["data_available"] = False
    payload["gpv"]["days"][0]["avg_outage_hours"] = None
    boxes = layout_stats_digest("weekly", WEEKLY_PERIOD, payload)
    assert _slot(boxes, "bar_value") == ["—", "4,2", "10,0", "13,3", "10,6", "4,7", "4,7"]
    assert _slot(boxes, "bar_axis") == ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]
    _assert_text_is_safe(boxes)


# ---------------------------------------------------------------------------
# Pixels: palette from design, spec overrides, footer URL
# ---------------------------------------------------------------------------


def test_pixels_use_design_palette_and_respect_a_custom_spec() -> None:
    spec = StatsDigestCardSpec.from_design()
    image = render_stats_digest("weekly", WEEKLY_PERIOD, _weekly_payload())
    assert image.getpixel((0, 0)) == spec.palette.canvas
    assert image.getpixel((540, 40)) == spec.palette.card
    assert image.getpixel((90, 240)) == spec.palette.warm_bg
    colors = dict((color, count) for count, color in (image.getcolors(maxcolors=2_000_000) or []))
    assert colors.get(spec.palette.orange, 0) > 2000
    assert colors.get(spec.palette.warm_bg, 0) > 50_000
    assert colors.get(spec.palette.dial_track, 0) > 10_000
    assert colors.get(spec.palette.graphite, 0) > 1000

    custom_palette = dataclasses.replace(spec.palette, orange=(0, 0, 255))
    custom_spec = dataclasses.replace(spec, palette=custom_palette)
    custom_image = render_stats_digest("weekly", WEEKLY_PERIOD, _weekly_payload(), spec=custom_spec)
    custom_colors = dict(
        (color, count) for count, color in (custom_image.getcolors(maxcolors=2_000_000) or [])
    )
    assert custom_colors.get((0, 0, 255), 0) > 2000
    # Bars and accents switched to the custom color; only the orange bulb icon
    # asset still carries the original brand orange.
    default_orange = colors.get(spec.palette.orange, 0)
    assert default_orange > 2000
    assert custom_colors.get(spec.palette.orange, 0) < default_orange * 0.2


def test_footer_url_comes_from_the_design_spec() -> None:
    spec = StatsDigestCardSpec.from_design()
    boxes = layout_stats_digest("weekly", WEEKLY_PERIOD, _weekly_payload(), spec=spec)
    assert _slot(boxes, "footer_url") == ["realtomchuk-source.github.io/SvitloSk"]

    custom = dataclasses.replace(spec, qr_url="https://example.org/app/")
    custom_boxes = layout_stats_digest("weekly", WEEKLY_PERIOD, _weekly_payload(), spec=custom)
    assert _slot(custom_boxes, "footer_url") == ["example.org/app"]

    without_url = dataclasses.replace(spec, qr_url="")
    url_less = layout_stats_digest("weekly", WEEKLY_PERIOD, _weekly_payload(), spec=without_url)
    assert _slot(url_less, "footer_url") == []
    _assert_text_is_safe(url_less)


# ---------------------------------------------------------------------------
# Fail-closed rendering (INV-STATS-003)
# ---------------------------------------------------------------------------


def _rejection_cases() -> list[tuple[str, str, dict[str, Any], str]]:
    waiting_weekly = _weekly_payload()
    waiting_weekly["status"] = "waiting"
    waiting_weekly["period"]["covered_days"] = 6
    waiting_weekly["period"]["missing_days"] = ["2026-12-20"]

    short_weekly = _weekly_payload()
    short_weekly["period"]["covered_days"] = 6
    short_weekly["period"]["missing_days"] = ["2026-12-20"]

    inconsistent_weekly = _weekly_payload()
    inconsistent_weekly["emergency"]["avg_hours_per_affected_house"] = 99.0

    waiting_monthly = _december_payload()
    waiting_monthly["status"] = "waiting"
    waiting_monthly["period"]["covered_days"] = 30
    waiting_monthly["period"]["missing_days"] = ["2026-12-31"]

    short_monthly = _december_payload()
    short_monthly["period"]["covered_days"] = 30
    short_monthly["period"]["missing_days"] = ["2026-12-31"]

    partial_fragment = _december_payload()
    partial_fragment["weeks"][1]["coverage"] = "partial"
    partial_fragment["weeks"][1]["covered_days"] = 4

    return [
        ("weekly", WEEKLY_PERIOD, waiting_weekly, "status"),
        ("weekly", WEEKLY_PERIOD, short_weekly, "not complete"),
        ("weekly", WEEKLY_PERIOD, inconsistent_weekly, "not publishable"),
        ("monthly", "2026-11", _november_partial_payload(), "not complete"),
        ("monthly", DECEMBER, waiting_monthly, "status"),
        ("monthly", DECEMBER, short_monthly, "not complete"),
        ("monthly", DECEMBER, partial_fragment, "not publishable"),
    ]


@pytest.mark.parametrize("renderer", [render_stats_digest, render_stats_digest_png])
def test_renderers_reject_partial_or_invalid_payloads(renderer: Any) -> None:
    for kind, period, payload, match in _rejection_cases():
        with pytest.raises(ValueError, match=match):
            renderer(kind, period, payload)


@pytest.mark.parametrize("renderer", [render_stats_digest, render_stats_digest_png])
def test_renderers_reject_invalid_kind_and_period(renderer: Any) -> None:
    weekly = _weekly_payload()
    with pytest.raises(ValueError, match="kind"):
        renderer("yearly", WEEKLY_PERIOD, weekly)
    with pytest.raises(ValueError, match="not publishable"):
        renderer("weekly", "2026-W50", weekly)
    with pytest.raises(ValueError, match="invalid ISO week"):
        renderer("weekly", "2026-W99", weekly)
    with pytest.raises(ValueError, match="object"):
        renderer("weekly", WEEKLY_PERIOD, ["not", "a", "mapping"])


# ---------------------------------------------------------------------------
# Borderless 4-card weekly series (THEME_DARK_TG + THEME_LIGHT_FB)
# ---------------------------------------------------------------------------


def _assert_no_overlaps(boxes: tuple[DigestTextBox, ...]) -> None:
    for idx, first in enumerate(boxes):
        assert first.x0 >= 36 and first.x1 <= CARD_WIDTH - 36, first
        assert first.text.strip(), first
        for second in boxes[idx + 1 :]:
            overlap = (
                first.x0 < second.x1
                and second.x0 < first.x1
                and first.y0 < second.y1
                and second.y0 < first.y1
            )
            assert not overlap, (first, second)


@pytest.mark.parametrize("theme_name", ["dark_tg", "light_fb"])
def test_weekly_series_4_cards_render_deterministically_with_no_overlaps(theme_name: str) -> None:
    theme = gfx.THEME_DARK_TG if theme_name == "dark_tg" else gfx.THEME_LIGHT_FB
    payload = _weekly_payload()
    first = gfx.render_weekly_series_pngs(WEEKLY_PERIOD, payload, theme=theme)
    second = gfx.render_weekly_series_pngs(WEEKLY_PERIOD, payload, theme=theme)
    assert first == second
    assert [slot for slot, _png in first] == ["summary", "gpv", "outages", "okrugs"]
    for slot, png_bytes in first:
        assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        with Image.open(io.BytesIO(png_bytes)) as img:
            assert img.width == CARD_WIDTH
            assert img.mode == "RGB"
            # Background matches the chosen theme (no blinding #FFFFFF).
            assert img.getpixel((4, 4)) == theme.bg
            assert img.getpixel((4, 4)) != (255, 255, 255)
        boxes = gfx.layout_weekly_card(slot, WEEKLY_PERIOD, payload, theme=theme)
        _assert_no_overlaps(boxes)


def test_weekly_series_bulb_silhouette_renders_pure_pillow_without_background() -> None:
    icon = gfx._render_bulb_silhouette(42, gfx.THEME_DARK_TG.brand_orange)
    assert icon.mode == "RGBA"
    assert icon.height == 42
    # Corners must be completely transparent (no square orange background!).
    assert icon.getpixel((0, 0))[3] == 0
    assert icon.getpixel((icon.width - 1, 0))[3] == 0
    assert icon.getpixel((0, icon.height - 1))[3] == 0
    # Contains opaque orange bulb pixels.
    alpha_band = list(icon.getchannel("A").get_flattened_data())
    assert sum(1 for a in alpha_band if a > 200) > 150


def test_weekly_gpv_card_handles_frozen_pre13_archive_without_hours_by_subqueue() -> None:
    frozen = _weekly_payload()
    frozen["gpv"].pop("houses_by_subqueue", None)
    for day_row in frozen["gpv"]["days"]:
        day_row.pop("hours_by_subqueue", None)
    png = gfx.render_weekly_card_png("gpv", WEEKLY_PERIOD, frozen, theme=gfx.THEME_DARK_TG)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    boxes = gfx.layout_weekly_card("gpv", WEEKLY_PERIOD, frozen, theme=gfx.THEME_DARK_TG)
    _assert_no_overlaps(boxes)
    assert any(box.text == "—" for box in boxes)


def test_weekly_cards_handle_zero_week() -> None:
    payload = _weekly_payload()
    payload["emergency"].update(
        events_count=0,
        affected_settlements=0,
        unique_houses_week=0,
        affected_addresses_pct=0.0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        peak_day=None,
        top_settlements=[],
    )
    payload["planned"].update(
        events_count=0,
        affected_settlements=0,
        unique_houses_week=0,
        affected_addresses_pct=0.0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        peak_day=None,
        top_settlements=[],
    )
    payload["gpv"]["avg_daily_outage_hours"] = 0.0
    payload["gpv"]["avg_hours_per_affected_house"] = 0.0
    payload["gpv"]["total_house_hours"] = 0.0
    payload["gpv"]["total_hours_by_subqueue"] = {
        sq: 0.0 for sq in payload["gpv"]["total_hours_by_subqueue"]
    }
    for day_row in payload["gpv"]["days"]:
        day_row["avg_outage_hours"] = 0.0
        day_row["hours_by_subqueue"] = {sq: 0.0 for sq in day_row["hours_by_subqueue"]}
    payload["combined"].update(
        affected_houses_week=0,
        affected_addresses_pct=0.0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
    )
    for row in payload["combined"]["by_okruh"]:
        row.update(
            affected_houses=0,
            affected_addresses_pct=0.0,
            total_house_hours=0.0,
            avg_hours_per_house=0.0,
        )
    for slot, _png in gfx.render_weekly_series_pngs(WEEKLY_PERIOD, payload):
        _assert_no_overlaps(gfx.layout_weekly_card(slot, WEEKLY_PERIOD, payload))


def test_weekly_summary_equal_fonts_and_extreme_hours_no_overlap() -> None:
    payload = _weekly_payload()
    for row in payload["combined"]["by_okruh"]:
        if row["affected_houses"] > 0:
            row["total_house_hours"] = round(row["affected_houses"] * 148.5, 1)
            row["avg_hours_per_house"] = 148.5
    payload["combined"].update(
        total_house_hours=round(
            sum(row["total_house_hours"] for row in payload["combined"]["by_okruh"]), 1
        ),
        avg_hours_per_affected_house=148.5,
    )
    boxes = gfx.layout_weekly_card("summary", WEEKLY_PERIOD, payload, theme=gfx.THEME_DARK_TG)
    _assert_no_overlaps(boxes)
    daily_h = next(box for box in boxes if box.slot == "hero_daily_0")
    week_h = next(box for box in boxes if box.slot == "hero_week_0")
    # Equal visual font height for both daily and weekly hero figures (1px glyph overshoot on '8').
    assert abs((daily_h.y1 - daily_h.y0) - (week_h.y1 - week_h.y0)) <= 2


def test_weekly_gpv_title_left_aligned_totals_and_missing_week_neutral_bar() -> None:
    payload = _weekly_payload()
    boxes = gfx.layout_weekly_card("gpv", WEEKLY_PERIOD, payload, theme=gfx.THEME_DARK_TG)
    _assert_no_overlaps(boxes)
    eyebrow = next(box for box in boxes if box.slot == "eyebrow")
    assert eyebrow.text == "ГРАФІК ПОГОДИННИХ ВІДКЛЮЧЕНЬ"
    hdr_week = next(box for box in boxes if box.slot == "gpv_hdr_week")
    sum_11 = next(box for box in boxes if box.slot == "gpv_sum_1.1")
    # Left edge of weekly total aligns with left edge of column header ("Тиждень").
    assert abs(sum_11.x0 - hdr_week.x0) <= 3

    # Missing total_hours_by_subqueue must NOT draw a 100% orange bar.
    no_totals = _weekly_payload()
    no_totals["gpv"].pop("total_hours_by_subqueue", None)
    img = gfx.render_weekly_card("gpv", WEEKLY_PERIOD, no_totals, theme=gfx.THEME_DARK_TG)
    # Sample midpoint of row 1.1 bar (around x=840, y=268): must be neutral, not brand orange.
    assert img.getpixel((900, 269)) != gfx.THEME_DARK_TG.bar_on


def test_weekly_outages_extreme_4_digit_events_no_overlap() -> None:
    payload = _weekly_payload()
    payload["emergency"]["events_count"] = 1234
    payload["emergency"]["affected_settlements"] = 105
    boxes = gfx.layout_weekly_card("outages", WEEKLY_PERIOD, payload, theme=gfx.THEME_DARK_TG)
    _assert_no_overlaps(boxes)


def test_weekly_okrugs_4a1_comparison_order_and_city_dedup() -> None:
    payload = _weekly_payload()
    boxes = gfx.layout_weekly_card("okrugs", WEEKLY_PERIOD, payload, theme=gfx.THEME_DARK_TG)
    _assert_no_overlaps(boxes)
    sec_label = next(box for box in boxes if box.slot == "okrugs_starostyn_label")
    comp_label = next(box for box in boxes if box.slot == "okrugs_comparison_label")
    assert sec_label.text == "старостинські округи"
    assert comp_label.text == "найменше без світла"
    city_box = next(box for box in boxes if box.slot == "okrug_city_name")
    top0_box = next(box for box in boxes if box.slot == "okrug_0_name")
    light_box = next(box for box in boxes if box.slot == "okrug_lightest_name")
    assert not any(box.slot == "okrug_lightest_tag" for box in boxes)
    assert city_box.text == "м. Старокостянтинів"
    assert light_box.text == "Самчиківський старостинський округ"
    # Visual order: city FIRST -> top-3 starostyn okrugs -> lightest okrug.
    assert city_box.y0 < top0_box.y0 < light_box.y0

    # When city_center has the highest hours, it still appears ONLY ONCE (first row).
    top_city = _weekly_payload()
    city_row = next(
        row for row in top_city["combined"]["by_okruh"] if row["okruh_id"] == "city_center"
    )
    city_row["avg_hours_per_house"] = 99.0
    city_row["total_house_hours"] = round(city_row["affected_houses"] * 99.0, 1)
    top_city["combined"]["total_house_hours"] = sum(
        row["total_house_hours"] for row in top_city["combined"]["by_okruh"]
    )
    top_city["combined"]["avg_hours_per_affected_house"] = round(
        top_city["combined"]["total_house_hours"] / top_city["combined"]["affected_houses_week"],
        1,
    )
    dedup_boxes = gfx.layout_weekly_card("okrugs", WEEKLY_PERIOD, top_city, theme=gfx.THEME_DARK_TG)
    _assert_no_overlaps(dedup_boxes)
    city_mentions = [box.text for box in dedup_boxes if box.text == "м. Старокостянтинів"]
    assert len(city_mentions) == 1
    starostyn_names = [
        box.text
        for box in dedup_boxes
        if box.slot.startswith("okrug_") and box.slot.endswith("_name")
    ]
    assert starostyn_names[0] == "м. Старокостянтинів"
    assert starostyn_names.count("м. Старокостянтинів") == 1


# ---------------------------------------------------------------------------
# Orange "найменше без світла" label & Facebook 4-square carousel (1440x1440)
# ---------------------------------------------------------------------------


def _box_has_color(
    image: Image.Image,
    box: DigestTextBox,
    target_rgb: tuple[int, int, int],
    *,
    tolerance: int = 24,
) -> bool:
    x0, y0 = max(0, box.x0 - 2), max(0, box.y0 - 2)
    x1, y1 = min(image.width, box.x1 + 2), min(image.height, box.y1 + 2)
    crop = image.crop((x0, y0, x1, y1))
    tr, tg, tb = target_rgb
    for r, g, b in crop.get_flattened_data():
        if abs(r - tr) <= tolerance and abs(g - tg) <= tolerance and abs(b - tb) <= tolerance:
            return True
    return False


def _assert_fb_no_overlaps(boxes: tuple[DigestTextBox, ...]) -> None:
    size = fb_gfx.FB_CARD_SIZE
    for idx, first in enumerate(boxes):
        assert first.x0 >= 36 and first.x1 <= size - 36, first
        assert first.y0 >= 24 and first.y1 <= size - 16, first
        assert first.text.strip(), first
        for second in boxes[idx + 1 :]:
            overlap = (
                first.x0 < second.x1
                and second.x0 < first.x1
                and first.y0 < second.y1
                and second.y0 < first.y1
            )
            assert not overlap, (first, second)


def test_okrugs_lightest_divider_label_is_orange_on_telegram_and_facebook() -> None:
    payload = _weekly_payload()
    tg_img = gfx.render_weekly_card("okrugs", WEEKLY_PERIOD, payload, theme=gfx.THEME_DARK_TG)
    tg_boxes = gfx.layout_weekly_card("okrugs", WEEKLY_PERIOD, payload, theme=gfx.THEME_DARK_TG)
    tg_label = next(b for b in tg_boxes if b.slot == "okrugs_comparison_label")
    assert _box_has_color(tg_img, tg_label, gfx.THEME_DARK_TG.accent_num)

    fb_img = fb_gfx.render_facebook_weekly_card("okrugs", WEEKLY_PERIOD, payload)
    fb_boxes = fb_gfx.layout_facebook_weekly_card("okrugs", WEEKLY_PERIOD, payload)
    fb_label = next(b for b in fb_boxes if b.slot == "okrugs_comparison_label")
    assert _box_has_color(fb_img, fb_label, gfx.THEME_LIGHT_FB.accent_num)


def test_facebook_weekly_carousel_4_squares_deterministic_and_no_overlaps() -> None:
    payload = _weekly_payload()
    first = fb_gfx.render_facebook_weekly_carousel_pngs(WEEKLY_PERIOD, payload)
    second = fb_gfx.render_facebook_weekly_carousel_pngs(WEEKLY_PERIOD, payload)
    assert first == second
    assert [slot for slot, _png in first] == ["summary", "gpv", "outages", "okrugs"]
    for slot, png_bytes in first:
        assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        with Image.open(io.BytesIO(png_bytes)) as img:
            assert img.size == (1440, 1440)
            assert img.mode == "RGB"
            assert img.getpixel((4, 4)) == gfx.THEME_LIGHT_FB.bg
            assert img.getpixel((4, 4)) != (255, 255, 255)
        boxes = fb_gfx.layout_facebook_weekly_card(slot, WEEKLY_PERIOD, payload)
        _assert_fb_no_overlaps(boxes)

    # Slide 1 teasers use full wording (no "ГПВ").
    s1_boxes = fb_gfx.layout_facebook_weekly_card("summary", WEEKLY_PERIOD, payload)
    s1_text = " ".join(b.text for b in s1_boxes)
    assert "02 · ГРАФІК" in s1_text
    assert "03 · ПОДІЇ" in s1_text
    assert "04 · ОКРУГИ" in s1_text
    assert "гпв" not in s1_text.lower()

    # Slide 3 shows TOP-4 settlements in both bands.
    s3_boxes = fb_gfx.layout_facebook_weekly_card("outages", WEEKLY_PERIOD, payload)
    em_top = [b.text for b in s3_boxes if b.slot.startswith("em_st_name_")]
    pl_top = [b.text for b in s3_boxes if b.slot.startswith("pl_st_name_")]
    assert len(em_top) == 4 and len(pl_top) == 4

    # Slide 4 city-first ordering and clean note wording.
    s4_boxes = fb_gfx.layout_facebook_weekly_card("okrugs", WEEKLY_PERIOD, payload)
    city_box = next(b for b in s4_boxes if b.slot == "okrug_city_name")
    top0_box = next(b for b in s4_boxes if b.slot == "okrug_0_name")
    light_box = next(b for b in s4_boxes if b.slot == "okrug_lightest_name")
    note_box = next(b for b in s4_boxes if b.slot == "okrugs_note")
    assert city_box.y0 < top0_box.y0 < light_box.y0
    assert "гпв" not in note_box.text.lower()
    assert "без подвійного підрахунку" not in note_box.text.lower()


def test_facebook_weekly_carousel_edge_cases() -> None:
    # Frozen pre-1.3 archive without optional subqueue fields.
    frozen = _weekly_payload()
    frozen["gpv"].pop("houses_by_subqueue", None)
    frozen["gpv"].pop("total_hours_by_subqueue", None)
    for day_row in frozen["gpv"]["days"]:
        day_row.pop("hours_by_subqueue", None)
    for slot in fb_gfx.FB_WEEKLY_SLOTS:
        _assert_fb_no_overlaps(fb_gfx.layout_facebook_weekly_card(slot, WEEKLY_PERIOD, frozen))
    gpv_img = fb_gfx.render_facebook_weekly_card("gpv", WEEKLY_PERIOD, frozen)
    # Missing weekly bar must stay neutral, not brand orange.
    assert gpv_img.getpixel((1180, 355)) != gfx.THEME_LIGHT_FB.bar_on

    # Zero week & extreme 4-digit events.
    zero = _weekly_payload()
    for sec in ("emergency", "planned"):
        zero[sec].update(
            events_count=0,
            affected_settlements=0,
            unique_houses_week=0,
            affected_addresses_pct=0.0,
            total_house_hours=0.0,
            avg_hours_per_affected_house=0.0,
            peak_day=None,
            top_settlements=[],
        )
    zero["gpv"].update(
        avg_daily_outage_hours=0.0,
        avg_hours_per_affected_house=0.0,
        total_house_hours=0.0,
        total_hours_by_subqueue={sq: 0.0 for sq in zero["gpv"]["total_hours_by_subqueue"]},
    )
    for day_row in zero["gpv"]["days"]:
        day_row["avg_outage_hours"] = 0.0
        day_row["hours_by_subqueue"] = {sq: 0.0 for sq in day_row["hours_by_subqueue"]}
    zero["combined"].update(
        affected_houses_week=0,
        affected_addresses_pct=0.0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
    )
    for row in zero["combined"]["by_okruh"]:
        row.update(
            affected_houses=0,
            affected_addresses_pct=0.0,
            total_house_hours=0.0,
            avg_hours_per_house=0.0,
        )
    for slot in fb_gfx.FB_WEEKLY_SLOTS:
        _assert_fb_no_overlaps(fb_gfx.layout_facebook_weekly_card(slot, WEEKLY_PERIOD, zero))
    zero_s3 = fb_gfx.layout_facebook_weekly_card("outages", WEEKLY_PERIOD, zero)
    assert any(b.text == "За тиждень не зафіксовано" for b in zero_s3)

    extreme = _weekly_payload()
    extreme["emergency"]["events_count"] = 1234
    extreme["emergency"]["affected_settlements"] = 105
    _assert_fb_no_overlaps(fb_gfx.layout_facebook_weekly_card("outages", WEEKLY_PERIOD, extreme))

    # City-center in top-3 appears only once; missing city_center handled cleanly.
    top_city = _weekly_payload()
    city_row = next(
        row for row in top_city["combined"]["by_okruh"] if row["okruh_id"] == "city_center"
    )
    city_row["avg_hours_per_house"] = 99.0
    city_row["total_house_hours"] = round(city_row["affected_houses"] * 99.0, 1)
    top_city["combined"]["total_house_hours"] = sum(
        row["total_house_hours"] for row in top_city["combined"]["by_okruh"]
    )
    top_city["combined"]["avg_hours_per_affected_house"] = round(
        top_city["combined"]["total_house_hours"] / top_city["combined"]["affected_houses_week"],
        1,
    )
    dedup_boxes = fb_gfx.layout_facebook_weekly_card("okrugs", WEEKLY_PERIOD, top_city)
    _assert_fb_no_overlaps(dedup_boxes)
    assert [b.text for b in dedup_boxes].count("м. Старокостянтинів") == 1

    no_city = _weekly_payload()
    for row in no_city["combined"]["by_okruh"]:
        if row["okruh_id"] == "city_center":
            row["okruh_id"] = "other_okruh"
            row["okruh_name"] = "Інший старостинський округ"
    no_city_boxes = fb_gfx.layout_facebook_weekly_card("okrugs", WEEKLY_PERIOD, no_city)
    _assert_fb_no_overlaps(no_city_boxes)
    assert not any(b.slot == "okrug_city_name" for b in no_city_boxes)


@pytest.mark.parametrize("period", ["2027-02", "2026-12", "2027-08"])
def test_monthly_series_dark_and_facebook_light_render_without_overlaps(period: str) -> None:
    payload = _month_payload(period)
    keys = [f"{i}.{j}" for i in range(1, 7) for j in range(1, 3)]
    payload["gpv"]["total_hours_by_subqueue"] = {
        sq: round(160.0 + idx * 3.0, 1) for idx, sq in enumerate(keys)
    }
    dark_pngs = gfx.render_monthly_series_pngs(period, payload, theme=gfx.THEME_DARK_TG)
    assert [slot for slot, _png in dark_pngs] == ["summary", "gpv", "outages", "okrugs"]
    assert dark_pngs == gfx.render_monthly_series_pngs(period, payload, theme=gfx.THEME_DARK_TG)
    for slot, png in dark_pngs:
        assert png
        boxes = gfx.layout_monthly_card(slot, period, payload, theme=gfx.THEME_DARK_TG)
        _assert_no_overlaps(boxes)

    fb_pngs = fb_gfx.render_facebook_monthly_carousel_pngs(period, payload)
    assert [slot for slot, _png in fb_pngs] == ["summary", "gpv", "outages", "okrugs"]
    assert fb_pngs == fb_gfx.render_facebook_monthly_carousel_pngs(period, payload)
    for slot, png in fb_pngs:
        img = Image.open(io.BytesIO(png))
        assert img.size == (fb_gfx.FB_CARD_SIZE, fb_gfx.FB_CARD_SIZE)
        assert img.mode == "RGB"
        boxes = fb_gfx.layout_facebook_monthly_card(slot, period, payload)
        _assert_fb_no_overlaps(boxes)


def test_monthly_series_zero_and_extreme_hours_no_overlap() -> None:
    zero = _december_payload()
    for sec in ("emergency", "planned"):
        zero[sec].update(
            events_count=0,
            canceled_count=0,
            affected_settlements=0,
            unique_houses_month=0,
            house_outage_occurrences=0,
            total_house_hours=0.0,
            avg_hours_per_affected_house=0.0,
            affected_addresses_pct=0.0,
            peak_day=None,
            top_settlements=[],
        )
    zero["gpv"].update(
        avg_daily_outage_hours=0.0,
        total_hours_by_subqueue={f"{i}.{j}": 0.0 for i in range(1, 7) for j in range(1, 3)},
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        affected_houses_month=0,
    )
    zero["gpv"]["days"] = []
    zero["combined"].update(
        affected_houses_month=0,
        affected_addresses_pct=0.0,
        total_house_hours=0.0,
        avg_hours_per_affected_house=0.0,
        avg_daily_hours_per_affected_house=0.0,
        overlap_house_hours=0.0,
    )
    for row in zero["combined"]["by_okruh"]:
        row.update(
            affected_houses=0,
            affected_addresses_pct=0.0,
            total_house_hours=0.0,
            avg_hours_per_house=0.0,
        )
    for slot in ("summary", "gpv", "outages", "okrugs"):
        _assert_no_overlaps(gfx.layout_monthly_card(slot, DECEMBER, zero))
        _assert_fb_no_overlaps(fb_gfx.layout_facebook_monthly_card(slot, DECEMBER, zero))
    zero_fb_out = fb_gfx.layout_facebook_monthly_card("outages", DECEMBER, zero)
    assert any(b.text == "За місяць не зафіксовано" for b in zero_fb_out)

    extreme = _december_payload()
    for row in extreme["combined"]["by_okruh"]:
        if row["affected_houses"] > 0:
            row["total_house_hours"] = round(row["affected_houses"] * 245.5, 1)
            row["avg_hours_per_house"] = 245.5
    extreme["combined"]["total_house_hours"] = round(
        sum(row["total_house_hours"] for row in extreme["combined"]["by_okruh"]), 1
    )
    extreme["combined"]["avg_hours_per_affected_house"] = 245.5
    extreme["combined"]["avg_daily_hours_per_affected_house"] = round(245.5 / 31.0, 1)
    extreme["emergency"]["events_count"] = 1234
    extreme["emergency"]["affected_settlements"] = 105
    for slot in ("summary", "outages", "okrugs"):
        _assert_no_overlaps(gfx.layout_monthly_card(slot, DECEMBER, extreme))
        _assert_fb_no_overlaps(fb_gfx.layout_facebook_monthly_card(slot, DECEMBER, extreme))
