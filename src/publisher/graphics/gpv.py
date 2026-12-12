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
    decode_qr_from_image,
    esc,
    fonts_css,
    load_design,
    qr_svg,
    verify_design_manifest,
)
from publisher.graphics.render import screenshot_html
from publisher.model import GpvSlice, IntervalRange, SubQueue

QUEUE_ORDER = ("1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2")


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
    design: dict[str, Any],
) -> str:
    palette = design["palette"]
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
    header_h = 26.0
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
    stack_top = row_y + (284 - stack_h) / 2
    warm_inset = ""
    if no_outage:
        warm_inset = (
            f'<div style="position:absolute;left:{half_x + 8}px;top:{row_y + 8}px;width:584px;height:268px;border-radius:17px;'
            f'background:{palette["warm_inset"]};border:1.5px solid {palette["warm_border"]};"></div>'
        )
    return f"""
{warm_inset}
<svg width="600" height="284" viewBox="0 0 600 284" style="position:absolute;left:{half_x}px;top:{row_y}px;">{_dial_svg(subqueue, palette, dial)}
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
) -> str:
    """Build the full GPV HTML document (1280x2464)."""
    palette = design["palette"]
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

    rows_html: list[str] = []
    grid = gpv["grid"]
    for row_index in range(6):
        row_y = 306 + row_index * (284 + 16)
        left_id, right_id = grid["order"][row_index]
        rows_html.append(
            f'<div style="position:absolute;left:40px;top:{row_y}px;width:1200px;height:284px;background:#FFFFFF;'
            f'border:1.5px solid {palette["card_border"]};border-radius:22px;box-sizing:border-box;">'
            f'<div style="position:absolute;left:600px;top:22px;width:1.5px;height:240px;background:{palette["divider"]};"></div></div>'
        )
        # Divider inside the pair card is at canvas x=640 (cells start at 40 / 640).
        for cell_index, queue_id in enumerate((left_id, right_id)):
            rows_html.append(
                _cell_html(
                    slice_model.subqueues[queue_id],
                    half_x=40 + cell_index * 600,
                    row_y=row_y,
                    design=design,
                )
            )

    qr_block = design["qr"]
    qr_markup = qr_svg(
        qr_block["url"],
        code_size=156,
        module_color=palette["state_off"],
        finder_color=palette["state_off"],
        icon_rel="assets/icon-cutout-orange.png",
        icon_size=39,
        design_dir=design_dir,
    )
    system_id = (
        gpv["footer"]["system_id_template"]
        .replace("ДД.ММ.РРРР", created_at.strftime("%d.%m.%Y"))
        .replace("ГГ:ХХ", created_at.strftime("%H:%M"))
    )
    legend = gpv["legend"]
    html_doc = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
{fonts_css(design_dir)}
html,body{{margin:0;padding:0;background:{palette["canvas"]};}}
.canvas{{position:relative;width:1280px;height:2464px;background:{palette["canvas"]};overflow:hidden;font-family:'Open Sans',sans-serif;}}
.badge{{position:absolute;left:{badge["x"]}px;top:{badge["y"]}px;width:{badge["width"]}px;height:{badge["height"]}px;background:{badge["background"]};border:1.5px solid {badge["border"]};border-radius:{badge["rx"]}px;display:flex;align-items:center;box-sizing:border-box;overflow:hidden;}}
.badge .bar{{width:{badge["accent_bar"]["width"]}px;height:{badge["accent_bar"]["height"]}px;background:{palette["state_on"]};border-radius:3px;margin:0 18px 0 20px;flex:none;}}
.badge .date{{font-family:'Roboto',sans-serif;font-weight:900;font-size:{badge["date_font"]}px;color:{badge["date_color"]};white-space:nowrap;}}
.badge .sep{{width:1.5px;height:36px;background:{badge["divider_color"]};margin:0 22px;flex:none;}}
.badge .wd{{font-family:'Open Sans',sans-serif;font-weight:800;font-size:{badge["weekday_font"]}px;letter-spacing:{badge["weekday_tracking"]}px;color:{badge["weekday_color"]};white-space:nowrap;}}
</style></head><body>
<div class="canvas">
<svg width="1280" height="2464" viewBox="0 0 1280 2464" xmlns="http://www.w3.org/2000/svg" style="position:absolute;inset:0;">
<rect x="{hero["card"]["x"]}" y="{hero["card"]["y"]}" width="{hero["card"]["width"]}" height="{hero["card"]["height"]}" rx="{hero["rx"]}" fill="#FFFFFF" stroke="{palette["card_border"]}" stroke-width="1.5"/>
<rect x="{hero["card"]["x"]}" y="{hero["card"]["y"] + 24}" width="{hero["accent_bar"]["width"]}" height="{hero["accent_bar"]["height"]}" rx="5" fill="{hero["accent_color"]}"/>
<text x="76" y="182" font-family="Open Sans" font-weight="800" font-size="{hero["title_font"]}" fill="{hero["title_color"]}">{esc(texts["gpv_title"])}</text>
<rect x="{hero["community_plaque"]["x"]}" y="{hero["community_plaque"]["y"]}" width="{hero["community_plaque"]["width"]}" height="{hero["community_plaque"]["height"]}" rx="{hero["community_rx"]}" fill="{hero["community_bg"]}" stroke="{hero["community_border"]}" stroke-width="1.5"/>
<g transform="translate(104 238) scale(1.15)"><path d="M0 13 C0 13 -10.5 4.5 -10.5 -3.5 A10.5 10.5 0 1 1 10.5 -3.5 C10.5 4.5 0 13 0 13 Z" fill="{palette["state_on"]}"/><circle cx="0" cy="-3.5" r="4.2" fill="#FFFFFF"/></g>
<text x="132" y="248" font-family="Open Sans" font-weight="800" font-size="{hero["community_font"]}" fill="{palette["state_off"]}">{esc(texts["community"])}</text>
<rect x="40" y="{legend["strip"]["y"]}" width="1200" height="{legend["strip"]["height"]}" rx="{legend["rx"]}" fill="#FFFFFF" stroke="{palette["card_border"]}" stroke-width="1.5"/>
<rect x="78" y="{legend["strip"]["y"] + 20}" width="36" height="16" rx="8" fill="{palette["state_on"]}"/>
<text x="126" y="{legend["strip"]["y"] + 37}" font-family="Open Sans" font-weight="700" font-size="{legend.get("left_font", 20)}" fill="{palette["state_off"]}">{esc(texts["legend_left"][0])}</text>
<rect x="286" y="{legend["strip"]["y"] + 20}" width="36" height="16" rx="8" fill="{palette["state_off"]}"/>
<text x="334" y="{legend["strip"]["y"] + 37}" font-family="Open Sans" font-weight="700" font-size="{legend.get("left_font", 20)}" fill="{palette["state_off"]}">{esc(texts["legend_left"][1])}</text>
<text x="1202" y="{legend["strip"]["y"] + 37}" font-family="Open Sans" font-weight="400" font-size="{legend["right_font"]}" fill="{palette["secondary"]}" text-anchor="end">{esc(texts["legend_right"])}</text>
<rect x="40" y="2184" width="1200" height="240" rx="24" fill="#FFFFFF" stroke="{palette["card_border"]}" stroke-width="1.5"/>
<rect x="40" y="2210" width="10" height="188" rx="5" fill="{palette["state_on"]}"/>
<text x="76" y="2258" font-family="Open Sans" font-weight="800" font-size="{gpv["footer"]["heading_font"]}" fill="{palette["state_off"]}">{esc(gpv["footer"]["heading"])}</text>
<text x="76" y="2304" font-family="Open Sans" font-weight="400" font-size="{gpv["footer"]["description_font"]}" fill="{palette["body_text"]}">{esc(gpv["footer"]["description"][0])}</text>
<text x="76" y="2338" font-family="Open Sans" font-weight="400" font-size="{gpv["footer"]["description_font"]}" fill="{palette["body_text"]}">{esc(gpv["footer"]["description"][1])}</text>
<text x="76" y="2398" font-family="Roboto" font-weight="500" font-size="{gpv["footer"]["system_id_font"]}" fill="{palette["secondary"]}">{esc(system_id)}</text>
<text x="{logo_text_x:.1f}" y="{logo_baseline:.1f}" font-family="Roboto" font-weight="900" font-size="{logo["font_size"]}" letter-spacing="{logo["letter_spacing"]}"><tspan fill="{palette["state_on"]}">Svitlo</tspan><tspan fill="{palette["state_off"]}">Sk</tspan></text>
</svg>
<img src="{asset_uri("assets/icon-dark.png", design_dir)}" style="position:absolute;left:40px;top:32px;width:{icon_size}px;height:{icon_size}px;"/>
<div class="badge"><span class="bar"></span><span class="date">{esc(date_label)}</span><span class="sep"></span><span class="wd">{esc(weekday)}</span></div>
{"".join(rows_html)}
<div style="position:absolute;left:1004px;top:2204px;width:200px;height:200px;background:#FFFFFF;border:1.5px solid {palette["card_border"]};border-radius:18px;box-sizing:border-box;">
<div style="position:absolute;left:22px;top:22px;">{qr_markup}</div>
</div>
</div>
</body></html>"""
    return html_doc


def render_gpv(
    slice_model: GpvSlice,
    *,
    created_at: datetime,
    design_dir: Path = DESIGN_DIR,
) -> Image.Image:
    """Render the GPV graphic after all gates pass (fail-closed)."""
    verify_design_manifest(design_dir)
    check_renderable(slice_model)
    design = load_design(design_dir)
    html_doc = build_gpv_html(
        slice_model, created_at=created_at, design=design, design_dir=design_dir
    )
    image = screenshot_html(html_doc, 1280, 2464)
    decoded = decode_qr_from_image(image)
    if decoded != design["qr"]["url"]:
        raise GraphicsRefused(f"QR decode failed: {decoded!r}")
    return image
