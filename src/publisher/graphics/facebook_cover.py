"""Facebook text-post cover renderer (TZ section 4.3; design 1.8 candidate).

1200x630 cover for the «Сьогодні» / «Прогноз на завтра» posts: the
Telegram journal-cover composition (logo, date badge, title, community
plaque, bulb with capsules) recomposed for the 1.91:1 canvas — never a
crop of the 1280x560 Telegram cover (design package section 2.3).
Geometry lives in design.json ``facebook_cover``.
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path
from typing import Any

from PIL import Image

from publisher.graphics.cover import _bulb_path, _text_width
from publisher.graphics.design import (
    DESIGN_DIR,
    asset_uri,
    esc,
    fonts_css,
    load_design,
    verify_design_manifest,
)
from publisher.graphics.render import screenshot_html

CAPSULE_COLORS_TODAY = {"O": "#F2B488", "S": "#ADB8C6"}
CAPSULE_COLORS_TOMORROW = {"W": "#FFFFFF", "S": "#98A6B9", "M": "#C7D2E0"}


def _capsules(
    pattern: str,
    colors: dict[str, str],
    base_lengths: dict[str, float],
    bg_cfg: dict[str, Any],
) -> str:
    center = bg_cfg["arc_center"]
    cx, cy = float(center["x"]), float(center["y"])
    inner_r = float(bg_cfg["inner_radius"])
    sector_from = float(bg_cfg["sector_deg"]["from"])
    step = float(bg_cfg["step_deg"])
    parts: list[str] = []
    for index, symbol in enumerate(pattern):
        angle = sector_from + index * step
        rad = math.radians(angle)
        base = base_lengths.get(symbol, 38.0)
        modulation = 0.88 + 0.12 * math.cos(
            (index / max(1, len(pattern) - 1)) * math.pi - math.pi / 2
        )
        length = base * modulation
        x = cx + math.cos(rad) * inner_r
        y = cy + math.sin(rad) * inner_r
        parts.append(
            f'<rect x="{x:.1f}" y="{y - 3.25:.1f}" width="{length:.1f}" height="6.5" '
            f'rx="3.25" fill="{colors[symbol]}" transform="rotate({angle:.2f} {x:.1f} {y:.1f})"/>'
        )
    return "".join(parts)


def _pin_svg(x: float, y: float, scale: float, color: str) -> str:
    return (
        f'<g transform="translate({x} {y}) scale({scale})">'
        f'<path d="M0 13 C0 13 -10.5 4.5 -10.5 -3.5 A10.5 10.5 0 1 1 10.5 -3.5 '
        f'C10.5 4.5 0 13 0 13 Z" fill="{color}"/>'
        f'<circle cx="0" cy="-3.5" r="4.2" fill="#FFFFFF"/></g>'
    )


def build_facebook_cover_html(
    design: dict[str, Any],
    variant: str,
    target: date,
    design_dir: Path = DESIGN_DIR,
) -> str:
    """Build the 1200x630 Facebook cover HTML from design.json parameters."""
    palette = design["palette"]
    texts = design["texts"]
    covers = design["covers"]
    spec_all = design["facebook_cover"]
    spec = spec_all[variant]
    is_tomorrow = variant == "tomorrow"
    month_name = texts["months_genitive"][target.month - 1]
    weekday = texts["weekdays_upper"][target.weekday()]
    date_label = f"{target.day} {month_name} {target.year}"
    pattern = covers["background_3d"]["patterns"][variant]
    bg_cfg = spec_all["background"]
    if is_tomorrow:
        capsules = _capsules(
            pattern, CAPSULE_COLORS_TOMORROW, {"W": 52.0, "S": 40.0, "M": 30.0}, bg_cfg
        )
        bg_fill = "url(#bgGrad)"
        bulb_stops = ("#E6EDF5", "#D2DCE9")
    else:
        capsules = _capsules(pattern, CAPSULE_COLORS_TODAY, {"O": 40.0, "S": 40.0}, bg_cfg)
        bg_fill = "#FFFFFF"
        bulb_stops = ("#F3EDE2", "#E6DCC9")
    bulb_d = _bulb_path(design_dir)
    bulb_c = bg_cfg["bulb_center"]
    bulb_transform = f"translate({bulb_c['x']} {bulb_c['y']}) scale({bg_cfg['bulb_scale']})"
    badge = spec["date_badge"]
    date_width = _text_width(date_label, "Roboto-Black.ttf", badge["date_font"], design_dir)
    weekday_width = _text_width(
        weekday, "OpenSans-ExtraBold.ttf", badge["weekday_font"], design_dir
    ) + len(weekday) * float(badge["tracking"])
    badge_left_w = round(28 + date_width + 30)
    badge_right_w = round(max(158, weekday_width + 68))
    badge_total_w = badge_left_w + badge_right_w
    badge_right = 1200 - int(badge["right_edge"])
    logo = spec["logo"]
    icon_size = int(spec_all["logo_icon_size"])
    visible = icon_size * 0.902
    logo_text_x = logo["x"] + icon_size + visible * 0.19 - icon_size * 0.0488
    logo_baseline = logo["y"] + icon_size / 2 + (spec_all["logo_font_size"] * 0.711) / 2
    plaque = spec["community_plaque"]
    pin = plaque["pin"]
    pin_color = palette["state_off"] if is_tomorrow else palette["state_on"]
    plaque_fill = "#FFFFFF" if is_tomorrow else palette["warm_bg"]
    plaque_stroke = palette["divider"] if is_tomorrow else palette["warm_border"]

    if is_tomorrow:
        top = spec["left_bar_top"]
        bottom = spec["left_bar_bottom"]
        left_bars = (
            f'<rect x="{top["x"]}" y="{top["y"]}" width="{top["width"]}" height="{top["height"]}" rx="5.5" fill="{palette["state_on"]}"/>'
            f'<rect x="{bottom["x"]}" y="{bottom["y"]}" width="{bottom["width"]}" height="{bottom["height"]}" rx="5.5" fill="{palette["secondary"]}"/>'
        )
        badge_spec = spec["status_badge"]
        rect = badge_spec["rect"]
        clock = badge_spec["clock"]
        warning = spec["warning_plaque"]
        wrect = warning["rect"]
        wicon = warning["icon"]
        middle = (
            f'<rect x="{rect["x"]}" y="{rect["y"]}" width="{rect["width"]}" height="{rect["height"]}" rx="{badge_spec["rx"]}" fill="#FFFFFF" stroke="{palette["divider"]}" stroke-width="1.5"/>'
            f'<circle cx="{clock["x"]}" cy="{clock["y"]}" r="{clock["r"]}" fill="none" stroke="{palette["state_on"]}" stroke-width="2.5"/>'
            f'<path d="M{clock["x"]} {clock["y"]} V{clock["y"] - 8} M{clock["x"]} {clock["y"]} H{clock["x"] + 7}" stroke="{palette["state_on"]}" stroke-width="2.5" stroke-linecap="round" fill="none"/>'
            f'<text x="{badge_spec["text"]["x"]}" y="{badge_spec["text"]["y"]}" font-family="Open Sans" font-weight="800" font-size="{badge_spec["font"]}" letter-spacing="{badge_spec["tracking"]}" fill="{palette["state_off"]}">{esc(badge_spec["text_value"])}</text>'
            f'<line x1="{badge_spec["line"]["x1"]}" y1="{badge_spec["line"]["y"]}" x2="{badge_spec["line"]["x2"]}" y2="{badge_spec["line"]["y"]}" stroke="#CBD5E1" stroke-width="2"/>'
            f'<rect x="{wrect["x"]}" y="{wrect["y"]}" width="{wrect["width"]}" height="{wrect["height"]}" rx="{warning["rx"]}" fill="{palette["warm_bg"]}" stroke="{palette["warm_border"]}" stroke-width="1.5"/>'
            f'<circle cx="{wicon["x"]}" cy="{wicon["y"]}" r="{wicon["r"]}" fill="none" stroke="{palette["state_on"]}" stroke-width="2.5"/>'
            f'<text x="{wicon["x"]}" y="{wicon["y"] + 7}" font-family="Open Sans" font-weight="800" font-size="20" fill="{palette["state_on"]}" text-anchor="middle">i</text>'
            f'<text x="{warning["text"]["x"]}" y="{warning["text"]["y"]}" font-family="Open Sans" font-weight="800" font-size="{warning["font"]}" fill="{palette["state_off"]}">{esc(warning["text_value"])}</text>'
        )
    else:
        bar = spec["left_bar"]
        left_bars = (
            f'<rect x="{bar["x"]}" y="{bar["y"]}" width="{bar["width"]}" height="{bar["height"]}" '
            f'rx="5.5" fill="{palette["state_on"]}"/>'
        )
        rule = spec["accent_rule"]["rect"]
        line = spec["accent_rule"]["line"]
        middle = (
            f'<rect x="{rule["x"]}" y="{rule["y"]}" width="{rule["width"]}" height="{rule["height"]}" rx="2.5" fill="{palette["state_on"]}"/>'
            f'<line x1="{line["x1"]}" y1="{line["y"]}" x2="{line["x2"]}" y2="{line["y"]}" stroke="{palette["divider"]}" stroke-width="2"/>'
        )

    grad = palette["cover_tomorrow_gradient"]
    card = spec_all["card"]
    title = spec["title"]
    html_doc = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
{fonts_css(design_dir)}
html,body{{margin:0;padding:0;background:{palette["canvas"]};}}
.canvas{{position:relative;width:1200px;height:630px;background:{palette["canvas"]};overflow:hidden;font-family:'Open Sans',sans-serif;}}
.badge{{position:absolute;top:{badge["y"]}px;right:{badge_right}px;width:{badge_total_w}px;height:{badge["height"]}px;background:#FFFFFF;border:1.5px solid {palette["chip_border"]};border-radius:{badge["rx"]}px;display:flex;align-items:stretch;box-sizing:border-box;box-shadow:0 4px 12px rgba(30,41,59,0.08);overflow:hidden;}}
.badge .seg-left{{width:{badge_left_w}px;display:flex;align-items:center;padding-left:28px;box-sizing:border-box;position:relative;flex:none;}}
.badge .bar{{position:absolute;left:12px;top:50%;transform:translateY(-50%);width:7px;height:36px;background:{palette["secondary"] if is_tomorrow else palette["state_on"]};border-radius:3px;flex:none;}}
.badge .date{{font-family:'Roboto',sans-serif;font-weight:900;font-size:{badge["date_font"]}px;color:{palette["state_off"]};white-space:nowrap;}}
.badge .seg-right{{flex:1;display:flex;align-items:center;justify-content:center;border-left:1.5px solid {palette["chip_border"]};}}
.badge .wd{{font-family:'Open Sans',sans-serif;font-weight:800;font-size:{badge["weekday_font"]}px;letter-spacing:{badge["tracking"]}px;color:{palette["secondary"] if is_tomorrow else palette["state_on"]};white-space:nowrap;}}
.logo-img{{position:absolute;left:{logo["x"]}px;top:{logo["y"]}px;width:{icon_size}px;height:{icon_size}px;}}
</style></head><body>
<div class="canvas">
<svg width="1200" height="630" viewBox="0 0 1200 630" xmlns="http://www.w3.org/2000/svg" style="position:absolute;inset:0;">
<defs>
<linearGradient id="bgGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{grad[0]}"/><stop offset="1" stop-color="{grad[1]}"/></linearGradient>
<linearGradient id="bulbGrad" x1="82%" y1="8%" x2="14%" y2="88%"><stop offset="0" stop-color="{bulb_stops[0]}"/><stop offset="1" stop-color="{bulb_stops[1]}"/></linearGradient>
<clipPath id="bulbClip"><path d="{bulb_d}" transform="{bulb_transform}"/></clipPath>
<clipPath id="cardClip"><rect x="{card["x"]}" y="{card["y"]}" width="{card["width"]}" height="{card["height"]}" rx="{card["rx"]}"/></clipPath>
<filter id="cardShadow" x="-5%" y="-5%" width="110%" height="120%"><feDropShadow dx="0" dy="5" stdDeviation="9" flood-color="#000000" flood-opacity="0.06"/></filter>
<filter id="bulbShadow1" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="5" dy="9" stdDeviation="8" flood-color="#000000" flood-opacity="0.10"/></filter>
<filter id="bulbShadow2" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="0" dy="1" stdDeviation="3.5" flood-color="#000000" flood-opacity="0.06"/></filter>
</defs>
<rect x="0" y="0" width="1200" height="630" fill="{palette["canvas"]}"/>
<rect x="{card["x"]}" y="{card["y"]}" width="{card["width"]}" height="{card["height"]}" rx="{card["rx"]}" fill="{bg_fill}" filter="url(#cardShadow)"/>
<g clip-path="url(#cardClip)">
<g transform="{bulb_transform}">
<path d="{bulb_d}" fill="{bulb_stops[1]}" filter="url(#bulbShadow1)"/>
<path d="{bulb_d}" fill="{bulb_stops[0]}" filter="url(#bulbShadow2)"/>
<path d="{bulb_d}" fill="url(#bulbGrad)"/>
<g clip-path="url(#bulbClip)"><path d="{bulb_d}" transform="translate(3.4 3.4)" fill="none" stroke="#FFFFFF" stroke-width="5.5" opacity="0.88"/></g>
</g>
{capsules}
{left_bars}
{middle}
<rect x="{plaque["rect"]["x"]}" y="{plaque["rect"]["y"]}" width="{plaque["rect"]["width"]}" height="{plaque["rect"]["height"]}" rx="{plaque["rx"]}" fill="{plaque_fill}" stroke="{plaque_stroke}" stroke-width="1.5"/>
{_pin_svg(pin["x"], pin["y"], pin["scale"], pin_color)}
</g>
<text x="{logo_text_x:.1f}" y="{logo_baseline:.1f}" font-family="Roboto" font-weight="900" font-size="{spec_all["logo_font_size"]}" letter-spacing="-1.6"><tspan fill="{palette["state_on"]}">Svitlo</tspan><tspan fill="{palette["state_off"]}">Sk</tspan></text>
<text x="{title["x"]}" y="{title["baseline"]}" font-family="Open Sans" font-weight="800" font-size="{title["font"]}" letter-spacing="{title["tracking"]}" fill="{palette["state_off"]}">{esc(texts["cover_title"])}</text>
<text x="{plaque["text"]["x"]}" y="{plaque["text"]["y"]}" font-family="Open Sans" font-weight="800" font-size="{plaque["font"]}" letter-spacing="-0.2" fill="{palette["state_off"]}">{esc(texts["community"])}</text>
</svg>
<img class="logo-img" src="{asset_uri("assets/icon-dark.png", design_dir)}"/>
<div class="badge"><div class="seg-left"><span class="bar"></span><span class="date">{esc(date_label)}</span></div><div class="seg-right"><span class="wd">{esc(weekday)}</span></div></div>
</div>
</body></html>"""
    return html_doc


def render_facebook_cover(
    variant: str,
    target: date,
    design_dir: Path = DESIGN_DIR,
) -> Image.Image:
    """Render a Facebook text-post cover (``today`` or ``tomorrow``)."""
    if variant not in {"today", "tomorrow"}:
        raise ValueError(f"unknown facebook cover variant: {variant}")
    verify_design_manifest(design_dir)
    design = load_design(design_dir)
    html_doc = build_facebook_cover_html(design, variant, target, design_dir)
    canvas_cfg = design["canvases"]["facebook_cover"]
    return screenshot_html(html_doc, int(canvas_cfg["width"]), int(canvas_cfg["height"]))
