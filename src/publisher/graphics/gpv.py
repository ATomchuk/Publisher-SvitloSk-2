"""GPV schedule graphic renderer (TZ section 4.4, design package section 5)."""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image

from publisher.graphics.design import (
    DESIGN_DIR,
    GraphicsRefused,
    asset_uri,
    esc,
    fonts_css,
    load_design,
    verify_design_manifest,
)
from publisher.graphics.render import screenshot_html
from publisher.model import GpvSlice, IntervalRange, SubQueue

QUEUE_ORDER = ("1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2")
#: Slice statuses that carry a drawable schedule (TZ 2.6).
RENDERABLE_STATUSES = frozenset({"initial", "updated", "canceled"})


def _slot_hhmm(slot: int) -> str:
    return "24:00" if slot == 48 else f"{(slot * 30) // 60:02d}:{(slot * 30) % 60:02d}"


def derive_intervals(grid_48: str) -> tuple[IntervalRange, ...]:
    """Derive outage intervals from grid_48 zero runs (design section 5.5)."""
    result: list[IntervalRange] = []
    start: int | None = None
    for k in range(48):
        char = grid_48[k] if k < len(grid_48) else "1"
        if char == "0" and start is None:
            start = k
        elif char == "1" and start is not None:
            result.append(IntervalRange(_slot_hhmm(start), _slot_hhmm(k)))
            start = None
    if start is not None:
        result.append(IntervalRange(_slot_hhmm(start), "24:00"))
    return tuple(result)


def _duration_label(grid_48: str) -> str:
    """Format outage duration: −X год with decimal comma (design section 5.6)."""
    hours = grid_48.count("0") * 0.5
    text = str(int(hours)) if hours == int(hours) else f"{hours:.1f}".replace(".", ",")
    return f"−{text} год"


def check_renderable(slice_model: GpvSlice) -> None:
    """Apply rendering gates; raise GraphicsRefused on any violation."""
    if slice_model.status == "waiting":
        raise GraphicsRefused("gpv slice is waiting: no schedule to render")
    if slice_model.status not in RENDERABLE_STATUSES:
        # TZ 2.6: an expired (past-date) schedule must never be drawn; the
        # caller freezes the dependent photo instead.
        raise GraphicsRefused(f"gpv slice status is {slice_model.status}: not renderable")
    if slice_model.unparsed_notice:
        raise GraphicsRefused(f"unparsed_notice present: {slice_model.unparsed_notice}")
    for queue_id in QUEUE_ORDER:
        subqueue = slice_model.subqueues.get(queue_id)
        if subqueue is None:
            raise GraphicsRefused(f"missing subqueue {queue_id}")
        if len(subqueue.grid_48) != 48 or set(subqueue.grid_48) - {"0", "1"}:
            raise GraphicsRefused(f"subqueue {queue_id}: grid_48 must be 48 chars of 0/1")
        if derive_intervals(subqueue.grid_48) != subqueue.intervals:
            raise GraphicsRefused(f"subqueue {queue_id}: intervals do not match grid_48")
        if len(subqueue.intervals) > 6:
            raise GraphicsRefused(f"subqueue {queue_id}: more than 6 periods")


def _dial_svg(subqueue: SubQueue, palette: dict[str, Any], dial: dict[str, Any]) -> str:
    cx = float(dial["cx_offset"])
    cy = float(dial["cy_offset"])
    radius_mid = float(dial["radius_mid"])
    length = float(dial["capsule_length"])
    thickness = float(dial["capsule_thickness"])
    inner_r = radius_mid - length / 2
    parts: list[str] = [
        f'<circle cx="{cx}" cy="{cy}" r="{radius_mid}" fill="none" stroke="{dial["track_color"]}" stroke-width="{length}"/>'
    ]
    for k in range(48):
        angle = math.radians(90 + (k + 0.5) * 7.5)
        x = cx + math.cos(angle) * inner_r
        y = cy + math.sin(angle) * inner_r
        color = palette["state_on"] if subqueue.grid_48[k] == "1" else palette["state_off"]
        parts.append(
            f'<rect x="{x:.1f}" y="{y - thickness / 2:.1f}" width="{length}" height="{thickness}" '
            f'rx="{thickness / 2}" fill="{color}" transform="rotate({math.degrees(angle):.2f} {x:.1f} {y:.1f})"/>'
        )
    for hour in dial["scale_hours"]:
        angle = math.radians(90 + hour * 15)
        x1 = cx + math.cos(angle) * dial["scale_ticks_radius"]["inner"]
        y1 = cy + math.sin(angle) * dial["scale_ticks_radius"]["inner"]
        x2 = cx + math.cos(angle) * dial["scale_ticks_radius"]["outer"]
        y2 = cy + math.sin(angle) * dial["scale_ticks_radius"]["outer"]
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{palette["state_off"]}" stroke-width="2"/>'
        )
        lx = cx + math.cos(angle) * float(dial["scale_label_radius"])
        ly = cy + math.sin(angle) * float(dial["scale_label_radius"])
        major = hour in (0, 6, 12, 18)
        font_size = dial["scale_major_font"] if major else dial["scale_minor_font"]
        weight = 900 if major else 700
        fill = palette["state_off"] if major else palette["secondary"]
        family = "Roboto"
        parts.append(
            f'<text x="{lx:.1f}" y="{ly:.1f}" font-family="{family}" font-weight="{weight}" '
            f'font-size="{font_size}" fill="{fill}" text-anchor="middle" dominant-baseline="central">{hour}</text>'
        )
    return "".join(parts)


def _cell_html(
    subqueue: SubQueue,
    *,
    half_x: int,
    row_y: int,
    row_h: int,
    design: dict[str, Any],
    palette: dict[str, Any],
) -> str:
    gpv = design["gpv"]
    dial = gpv["dial"]
    stack = gpv["interval_stack"]
    no_outage = set(subqueue.grid_48) == {"1"}
    number_color = palette["state_on"] if no_outage else palette["state_off"]
    # Interval stack parameters by period count (design section 5.7).
    periods = len(subqueue.intervals)
    params = next((p for p in stack["base"] if p["periods"] == periods), stack["base"][-1])
    plate_h = float(params["height"])
    plate_gap = float(params["gap"])
    plate_font = params["font"]
    header_h = float(stack["microheader_font"]) * 1.4 + 8.0
    if no_outage:
        plates_h = 54.0
        chips = (
            f'<div style="height:54px;background:{palette["chip_none_bg"]};border:1.5px solid {palette["chip_none_border"]};'
            f'border-radius:13px;display:flex;align-items:center;padding:0 18px;box-sizing:border-box;">'
            f'<span style="width:11px;height:11px;border-radius:50%;background:{palette["state_on"]};margin-right:14px;flex:none;"></span>'
            f"<span style=\"font-family:'Open Sans',sans-serif;font-weight:800;font-size:20.5px;color:{palette['warm_text']};\">Без відключень</span></div>"
        )
    else:
        plates_h = periods * plate_h + max(0, periods - 1) * plate_gap
        chip_parts: list[str] = []
        for interval in subqueue.intervals:
            chip_parts.append(
                f'<div style="height:{plate_h}px;background:{palette["chip_bg"]};border:1.5px solid {palette["chip_border"]};'
                f'border-radius:13px;display:flex;align-items:center;padding:0 18px;box-sizing:border-box;margin-top:{plate_gap if chip_parts else 0}px;">'
                f'<span style="width:10px;height:10px;border-radius:50%;background:{palette["state_off"]};margin-right:16px;flex:none;"></span>'
                f"<span style=\"font-family:'Roboto',sans-serif;font-weight:700;font-size:{plate_font}px;color:{palette['state_off']};\">{esc(interval.start)}–{esc(interval.end)}</span></div>"
            )
        chips = "".join(chip_parts)
    stack_h = header_h + plates_h
    stack_top = row_y + (row_h - stack_h) / 2
    warm_inset = ""
    if no_outage:
        warm_inset = (
            f'<div style="position:absolute;left:{half_x + 8}px;top:{row_y + 8}px;width:584px;height:{row_h - 16}px;border-radius:17px;'
            f'background:{palette["warm_inset"]};border:1.5px solid {palette["warm_border"]};"></div>'
        )
    return f"""
{warm_inset}
<svg width="600" height="{row_h}" viewBox="0 0 600 {row_h}" style="position:absolute;left:{half_x}px;top:{row_y}px;">{_dial_svg(subqueue, palette, dial)}
<text x="{dial["cx_offset"]}" y="{dial["cy_offset"] + 6}" font-family="Roboto" font-weight="900" font-size="{dial["number_font"]}" fill="{number_color}" text-anchor="middle">{esc(subqueue.queue_id)}</text>
<text x="{dial["cx_offset"]}" y="{dial["cy_offset"] + 40}" font-family="Open Sans" font-weight="700" font-size="{dial["duration_font"]}" fill="{palette["secondary"]}" text-anchor="middle">{esc(_duration_label(subqueue.grid_48))}</text>
</svg>
<div style="position:absolute;left:{half_x + stack["x_offset"]}px;top:{stack_top}px;width:{stack["width"]}px;">
<div style="font-family:'Open Sans',sans-serif;font-weight:700;font-size:{stack["microheader_font"]}px;letter-spacing:1.1px;color:{palette["secondary"]};margin-bottom:8px;">ВІДКЛЮЧЕННЯ</div>
{chips}
</div>"""


def build_gpv_html(
    slice_model: GpvSlice,
    *,
    created_at: datetime,
    design: dict[str, Any],
    design_dir: Path = DESIGN_DIR,
    variant: str = "today",
) -> str:
    """Build the full GPV HTML document (canvas size from design.json)."""
    is_tomorrow = variant == "tomorrow"
    palette = design["palette"]
    if is_tomorrow:
        palette = {
            **palette,
            "card_border": palette["tomorrow_card_border"],
            "divider": palette["tomorrow_divider"],
            "chip_bg": palette["tomorrow_chip_bg"],
            "chip_border": palette["tomorrow_card_border"],
            "chip_none_bg": palette["tomorrow_none_bg"],
            "chip_none_border": palette["tomorrow_none_border"],
            "warm_inset": palette["tomorrow_inset_bg"],
            "warm_border": palette["tomorrow_card_border"],
        }
    gpv = design["gpv"]
    texts = design["texts"]
    target_date = datetime.strptime(slice_model.date, "%Y-%m-%d").date()
    date_label = target_date.strftime("%d.%m.%Y")
    weekday = texts["weekdays_upper"][target_date.weekday()]
    badge = gpv["date_badge"]
    hero = gpv["hero"]
    logo = gpv["logo_lockup"]
    icon_size = int(logo["icon_size"])
    logo_text_x = 40 + icon_size + logo["visible_size"] * logo["gap_ratio"] - icon_size * 0.0488
    logo_baseline = 32 + icon_size / 2 + logo["cap_height"] / 2
    if is_tomorrow:
        plaque_bg = "#FFFFFF"
        plaque_border = palette["tomorrow_card_border"]
        pin_fill = palette["state_off"]
        badge_accent = palette["secondary"]
        grad = palette["cover_tomorrow_gradient"]
        canvas_bg = f"linear-gradient(180deg, {grad[0]}, {grad[1]})"
    else:
        plaque_bg = hero["community_bg"]
        plaque_border = hero["community_border"]
        pin_fill = palette["state_on"]
        badge_accent = palette["state_on"]
        canvas_bg = palette["canvas"]

    rows_html: list[str] = []
    grid = gpv["grid"]
    row_h = int(grid["row_height"])
    row_gap = int(grid["row_gap"])
    for row_index in range(6):
        row_y = 306 + row_index * (row_h + row_gap)
        left_id, right_id = grid["order"][row_index]
        rows_html.append(
            f'<div style="position:absolute;left:40px;top:{row_y}px;width:1200px;height:{row_h}px;background:#FFFFFF;'
            f'border:1.5px solid {palette["card_border"]};border-radius:22px;box-sizing:border-box;">'
            f'<div style="position:absolute;left:600px;top:22px;width:1.5px;height:{row_h - 44}px;background:{palette["divider"]};"></div></div>'
        )
        # Divider inside the pair card is at canvas x=640 (cells start at 40 / 640).
        for cell_index, queue_id in enumerate((left_id, right_id)):
            rows_html.append(
                _cell_html(
                    slice_model.subqueues[queue_id],
                    half_x=40 + cell_index * 600,
                    row_y=row_y,
                    row_h=row_h,
                    design=design,
                    palette=palette,
                )
            )

    legend = gpv["legend"]
    canvas_cfg = design["canvases"]["gpv_graphic"]
    canvas_w = int(canvas_cfg["width"])
    canvas_h = int(canvas_cfg["height"])
    strip = legend["strip"]
    strip_y = int(strip["y"])
    strip_h = int(strip["height"])
    swatch_dy = (strip_h - 16) / 2
    legend_text_dy = strip_h / 2 + float(legend.get("left_font", 20)) * 0.36
    html_doc = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
{fonts_css(design_dir)}
html,body{{margin:0;padding:0;background:{canvas_bg};}}
.canvas{{position:relative;width:{canvas_w}px;height:{canvas_h}px;background:{canvas_bg};overflow:hidden;font-family:'Open Sans',sans-serif;}}
.badge{{position:absolute;left:{badge["x"]}px;top:{badge["y"]}px;width:{badge["width"]}px;height:{badge["height"]}px;background:{badge["background"]};border:1.5px solid {badge["border"]};border-radius:{badge["rx"]}px;display:flex;align-items:center;box-sizing:border-box;overflow:hidden;}}
.badge .bar{{width:{badge["accent_bar"]["width"]}px;height:{badge["accent_bar"]["height"]}px;background:{badge_accent};border-radius:3px;margin:0 18px 0 20px;flex:none;}}
.badge .date{{font-family:'Roboto',sans-serif;font-weight:900;font-size:{badge["date_font"]}px;color:{badge["date_color"]};white-space:nowrap;}}
.badge .sep{{width:1.5px;height:36px;background:{badge["divider_color"]};margin:0 18px;flex:none;}}
.badge .wd{{font-family:'Open Sans',sans-serif;font-weight:800;font-size:{badge["weekday_font"]}px;letter-spacing:{badge["weekday_tracking"]}px;color:{badge_accent};white-space:nowrap;}}
</style></head><body>
<div class="canvas">
<svg width="{canvas_w}" height="{canvas_h}" viewBox="0 0 {canvas_w} {canvas_h}" xmlns="http://www.w3.org/2000/svg" style="position:absolute;inset:0;">
<rect x="{hero["card"]["x"]}" y="{hero["card"]["y"]}" width="{hero["card"]["width"]}" height="{hero["card"]["height"]}" rx="{hero["rx"]}" fill="#FFFFFF" stroke="{palette["card_border"]}" stroke-width="1.5"/>
<rect x="{hero["card"]["x"]}" y="{hero["card"]["y"] + 24}" width="{hero["accent_bar"]["width"]}" height="{hero["accent_bar"]["height"]}" rx="5" fill="{hero["accent_color"]}"/>
<text x="76" y="182" font-family="Open Sans" font-weight="800" font-size="{hero["title_font"]}" fill="{hero["title_color"]}">{esc(texts["gpv_title"])}</text>
<rect x="{hero["community_plaque"]["x"]}" y="{hero["community_plaque"]["y"]}" width="{hero["community_plaque"]["width"]}" height="{hero["community_plaque"]["height"]}" rx="{hero["community_rx"]}" fill="{plaque_bg}" stroke="{plaque_border}" stroke-width="1.5"/>
<g transform="translate(104 238) scale(1.15)"><path d="M0 13 C0 13 -10.5 4.5 -10.5 -3.5 A10.5 10.5 0 1 1 10.5 -3.5 C10.5 4.5 0 13 0 13 Z" fill="{pin_fill}"/><circle cx="0" cy="-3.5" r="4.2" fill="#FFFFFF"/></g>
<text x="132" y="248" font-family="Open Sans" font-weight="800" font-size="{hero["community_font"]}" fill="{palette["state_off"]}">{esc(texts["community"])}</text>
<rect x="40" y="{strip_y}" width="1200" height="{strip_h}" rx="{legend["rx"]}" fill="#FFFFFF" stroke="{palette["card_border"]}" stroke-width="1.5"/>
<rect x="78" y="{strip_y + swatch_dy:.1f}" width="36" height="16" rx="8" fill="{palette["state_on"]}"/>
<text x="126" y="{strip_y + legend_text_dy:.1f}" font-family="Open Sans" font-weight="700" font-size="{legend.get("left_font", 20)}" fill="{palette["state_off"]}">{esc(texts["legend_left"][0])}</text>
<rect x="286" y="{strip_y + swatch_dy:.1f}" width="36" height="16" rx="8" fill="{palette["state_off"]}"/>
<text x="334" y="{strip_y + legend_text_dy:.1f}" font-family="Open Sans" font-weight="700" font-size="{legend.get("left_font", 20)}" fill="{palette["state_off"]}">{esc(texts["legend_left"][1])}</text>
<text x="1202" y="{strip_y + legend_text_dy:.1f}" font-family="Open Sans" font-weight="400" font-size="{legend["right_font"]}" fill="{palette["secondary"]}" text-anchor="end">{esc(texts["legend_right"])}</text>
<text x="{logo_text_x:.1f}" y="{logo_baseline:.1f}" font-family="Roboto" font-weight="900" font-size="{logo["font_size"]}" letter-spacing="{logo["letter_spacing"]}"><tspan fill="{palette["state_on"]}">Svitlo</tspan><tspan fill="{palette["state_off"]}">Sk</tspan></text>
</svg>
<img src="{asset_uri("assets/icon-dark.png", design_dir)}" style="position:absolute;left:40px;top:32px;width:{icon_size}px;height:{icon_size}px;"/>
<div class="badge"><span class="bar"></span><span class="date">{esc(date_label)}</span><span class="sep"></span><span class="wd">{esc(weekday)}</span></div>
{"".join(rows_html)}
</div>
</body></html>"""
    return html_doc


def render_gpv(
    slice_model: GpvSlice,
    *,
    created_at: datetime,
    design_dir: Path = DESIGN_DIR,
    variant: str = "today",
) -> Image.Image:
    """Render the GPV graphic after all gates pass (fail-closed)."""
    if variant not in {"today", "tomorrow"}:
        raise GraphicsRefused(f"unknown GPV variant: {variant!r}")
    verify_design_manifest(design_dir)
    check_renderable(slice_model)
    design = load_design(design_dir)
    html_doc = build_gpv_html(
        slice_model,
        created_at=created_at,
        design=design,
        design_dir=design_dir,
        variant=variant,
    )
    canvas_cfg = design["canvases"]["gpv_graphic"]
    return screenshot_html(html_doc, int(canvas_cfg["width"]), int(canvas_cfg["height"]))
