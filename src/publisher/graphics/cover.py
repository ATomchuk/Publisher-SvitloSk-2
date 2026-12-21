"""Journal cover renderer (TZ section 4.4, design package section 6)."""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path
from typing import Any

from PIL import Image, ImageFont

from publisher.graphics.design import (
    DESIGN_DIR,
    asset_uri,
    esc,
    fonts_css,
    load_design,
    verify_design_manifest,
)
from publisher.graphics.render import screenshot_html


def _text_width(text: str, font_file: str, size: float, design_dir: Path) -> float:
    font = ImageFont.truetype(str(design_dir / "fonts" / font_file), size=int(round(size)))
    return font.getlength(text)


def _bulb_path(design_dir: Path) -> str:
    svg = (design_dir / "assets" / "etalon-bulb-path.svg").read_text(encoding="utf-8")
    match = re.search(r'<path[^>]*\bd="([^"]+)"', svg)
    if not match:
        raise ValueError("etalon bulb path not found")
    return match.group(1)


def _capsules(
    pattern: str,
    colors: dict[str, str],
    base_lengths: dict[str, float],
    *,
    cx: float,
    cy: float,
    start_deg: float,
    step_deg: float,
    inner_radius: float,
) -> str:
    parts: list[str] = []
    for index, symbol in enumerate(pattern):
        angle = start_deg - index * step_deg
        rad = math.radians(angle)
        base = base_lengths.get(symbol, 38.0)
        modulation = 0.88 + 0.12 * math.cos(
            (index / max(1, len(pattern) - 1)) * math.pi - math.pi / 2
        )
        length = base * modulation
        x = cx + math.cos(rad) * inner_radius
        y = cy + math.sin(rad) * inner_radius
        parts.append(
            f'<rect x="{x:.1f}" y="{y - 3.25:.1f}" width="{length:.1f}" height="6.5" '
            f'rx="3.25" fill="{colors[symbol]}" transform="rotate({angle:.2f} {x:.1f} {y:.1f})"/>'
        )
    return "".join(parts)


def build_cover_html(
    design: dict[str, Any],
    variant: str,
    target: date,
    design_dir: Path = DESIGN_DIR,
) -> str:
    """Build the cover HTML document from design.json parameters."""
    palette = design["palette"]
    covers = design["covers"]
    texts = design["texts"]
    spec = covers[variant]
    is_tomorrow = variant == "tomorrow"
    month_name = texts["months_genitive"][target.month - 1]
    weekday = texts["weekdays_upper"][target.weekday()]
    date_label = f"{target.day} {month_name} {target.year}"
    bg3d = covers["background_3d"]
    pattern = bg3d["patterns"][variant]
    colors = bg3d["capsule_colors"][variant]
    lengths = {k: float(v) for k, v in bg3d["capsule_lengths"][variant].items()}
    bulb_stops = tuple(bg3d["bulb_gradient"][variant])
    arc = bg3d["arc_center"]
    bulb = bg3d["bulb_center"]
    bulb_scale = bg3d["bulb_scale"]
    capsules = _capsules(
        pattern,
        colors,
        lengths,
        cx=float(arc["x"]),
        cy=float(arc["y"]),
        start_deg=float(bg3d["sector_deg"]["to"]),
        step_deg=float(bg3d["step_deg"]),
        inner_radius=float(bg3d["inner_radius"]),
    )
    card_fill = "url(#cardGrad)" if is_tomorrow else palette["card"]
    bulb_d = _bulb_path(design_dir)
    bulb_transform = f"translate({bulb['x']} {bulb['y']}) scale({bulb_scale})"
    badge = spec["date_badge"]
    # Badge segment widths per design package section 6.2 formula.
    date_width = _text_width(date_label, "Roboto-Black.ttf", badge["date_font"], design_dir)
    weekday_width = (
        _text_width(weekday, "OpenSans-ExtraBold.ttf", badge["weekday_font"], design_dir)
        + len(weekday) * 1.8
    )
    badge_left_w = round(28 + date_width + 30)
    badge_right_w = round(max(158, weekday_width + 68))
    badge_total_w = badge_left_w + badge_right_w
    logo = spec["logo"]
    icon_size = covers["logo_icon_size"]
    visible = icon_size * 0.902
    logo_text_x = logo["x"] + icon_size + visible * 0.19 - icon_size * 0.0488
    logo_baseline = logo["y"] + icon_size / 2 + (covers["logo_font_size"] * 0.711) / 2
    title = spec["title"]
    plaque = spec["community_plaque"]
    pin = plaque["pin"]
    pin_color = palette["state_off"] if is_tomorrow else palette["state_on"]
    pin_path = (
        f'<g transform="translate({pin["x"]} {pin["y"]}) scale({pin["scale"]})">'
        f'<path d="M0 13 C0 13 -10.5 4.5 -10.5 -3.5 A10.5 10.5 0 1 1 10.5 -3.5 '
        f'C10.5 4.5 0 13 0 13 Z" fill="{pin_color}"/>'
        f'<circle cx="0" cy="-3.5" r="4.2" fill="#FFFFFF"/></g>'
    )

    def left_bars() -> str:
        if is_tomorrow:
            top = spec["left_bar_top"]
            bottom = spec["left_bar_bottom"]
            return (
                f'<rect x="{top["x"]}" y="{top["y"]}" width="{top["width"]}" height="{top["height"]}" rx="5.5" fill="{palette["state_on"]}"/>'
                f'<rect x="{bottom["x"]}" y="{bottom["y"]}" width="{bottom["width"]}" height="{bottom["height"]}" rx="5.5" fill="{palette["secondary"]}"/>'
            )
        bar = spec["left_bar"]
        return (
            f'<rect x="{bar["x"]}" y="{bar["y"]}" width="{bar["width"]}" height="{bar["height"]}" '
            f'rx="5.5" fill="{palette["state_on"]}"/>'
        )

    def middle_tomorrow() -> str:
        if not is_tomorrow:
            rule = spec["accent_rule"]["rect"]
            line = spec["accent_rule"]["line"]
            return (
                f'<rect x="{rule["x"]}" y="{rule["y"]}" width="{rule["width"]}" height="{rule["height"]}" rx="2.5" fill="{palette["state_on"]}"/>'
                f'<line x1="{line["x1"]}" y1="{line["y"]}" x2="{line["x2"]}" y2="{line["y"]}" stroke="{palette["divider"]}" stroke-width="2"/>'
            )
        badge_spec = spec["status_badge"]
        rect = badge_spec["rect"]
        clock = badge_spec["clock"]
        warning = spec["warning_plaque"]
        wrect = warning["rect"]
        wicon = warning["icon"]
        return (
            f'<rect x="{rect["x"]}" y="{rect["y"]}" width="{rect["width"]}" height="{rect["height"]}" rx="{badge_spec["rx"]}" fill="#FFFFFF" stroke="{palette["divider"]}" stroke-width="1.5"/>'
            f'<circle cx="{clock["x"]}" cy="{clock["y"]}" r="{clock["r"]}" fill="none" stroke="{palette["state_on"]}" stroke-width="2.5"/>'
            f'<path d="M{clock["x"]} {clock["y"]} V{clock["y"] - 8} M{clock["x"]} {clock["y"]} H{clock["x"] + 7}" stroke="{palette["state_on"]}" stroke-width="2.5" stroke-linecap="round" fill="none"/>'
            f'<text x="{badge_spec["text"]["x"]}" y="{badge_spec["text"]["y"]}" font-family="Open Sans" font-weight="800" font-size="{badge_spec["font"]}" letter-spacing="{badge_spec["tracking"]}" fill="{palette["state_off"]}">{esc(badge_spec["text_value"])}</text>'
            f'<line x1="{badge_spec["line"]["x1"]}" y1="{badge_spec["line"]["y"]}" x2="{badge_spec["line"]["x2"]}" y2="{badge_spec["line"]["y"]}" stroke="#CBD5E1" stroke-width="2"/>'
            f'<rect x="{wrect["x"]}" y="{wrect["y"]}" width="{wrect["width"]}" height="{wrect["height"]}" rx="{warning["rx"]}" fill="{palette["warm_bg"]}" stroke="{palette["warm_border"]}" stroke-width="1.5"/>'
            f'<circle cx="{wicon["x"]}" cy="{wicon["y"]}" r="{wicon["r"]}" fill="none" stroke="{palette["state_on"]}" stroke-width="2.5"/>'
            f'<text x="{wicon["x"]}" y="{wicon["y"] + 7}" font-family="Open Sans" font-weight="800" font-size="20" fill="{palette["state_on"]}" text-anchor="middle">i</text>'
            f'<text x="{warning["text"]["x"]}" y="{warning["text"]["y"]}" font-family="Open Sans" font-weight="800" font-size="{warning["font"]}" fill="{palette["state_off"]}">Попередні дані · <tspan fill="{palette["warm_text"]}">Можливі зміни</tspan></text>'
        )

    plaque_fill = "#FFFFFF" if is_tomorrow else palette["warm_bg"]
    plaque_stroke = palette["divider"] if is_tomorrow else palette["warm_border"]
    html_doc = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
{fonts_css(design_dir)}
html,body{{margin:0;padding:0;background:{palette["canvas"]};}}
.canvas{{position:relative;width:1280px;height:560px;background:{palette["canvas"]};overflow:hidden;font-family:'Open Sans',sans-serif;}}
.badge{{position:absolute;top:{badge["y"]}px;right:{1280 - badge["right_edge"]}px;width:{badge_total_w}px;height:{badge["height"]}px;background:#FFFFFF;border:1.5px solid {palette["chip_border"]};border-radius:{badge["rx"]}px;display:flex;align-items:stretch;box-sizing:border-box;box-shadow:0 4px 12px rgba(30,41,59,0.08);overflow:hidden;}}
.badge .seg-left{{width:{badge_left_w}px;display:flex;align-items:center;padding-left:28px;box-sizing:border-box;position:relative;flex:none;}}
.badge .bar{{position:absolute;left:12px;top:50%;transform:translateY(-50%);width:7px;height:36px;background:{palette["state_on"]};border-radius:3px;flex:none;}}
.badge .date{{font-family:'Roboto',sans-serif;font-weight:900;font-size:{badge["date_font"]}px;color:{palette["state_off"]};white-space:nowrap;}}
.badge .seg-right{{flex:1;display:flex;align-items:center;justify-content:center;border-left:1.5px solid {palette["chip_border"]};}}
.badge .wd{{font-family:'Open Sans',sans-serif;font-weight:800;font-size:{badge["weekday_font"]}px;letter-spacing:1.8px;color:{palette["state_on"]};white-space:nowrap;}}
.logo-img{{position:absolute;left:{logo["x"]}px;top:{logo["y"]}px;width:{icon_size}px;height:{icon_size}px;}}
</style></head><body>
<div class="canvas">
<svg width="1280" height="560" viewBox="0 0 1280 560" xmlns="http://www.w3.org/2000/svg" style="position:absolute;inset:0;">
<defs>
<linearGradient id="cardGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#EFF3F8"/><stop offset="1" stop-color="#E3E9F2"/></linearGradient>
<linearGradient id="bulbGrad" x1="82%" y1="8%" x2="14%" y2="88%"><stop offset="0" stop-color="{bulb_stops[0]}"/><stop offset="1" stop-color="{bulb_stops[1]}"/></linearGradient>
<clipPath id="cardClip"><rect x="28" y="28" width="1224" height="504" rx="26"/></clipPath>
<clipPath id="bulbClip"><path d="{bulb_d}" transform="{bulb_transform}"/></clipPath>
<filter id="cardShadow" x="-5%" y="-5%" width="110%" height="120%"><feDropShadow dx="0" dy="5" stdDeviation="9" flood-color="#000000" flood-opacity="0.06"/></filter>
<filter id="bulbShadow1" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="5" dy="9" stdDeviation="8" flood-color="#000000" flood-opacity="0.10"/></filter>
<filter id="bulbShadow2" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="0" dy="1" stdDeviation="3.5" flood-color="#000000" flood-opacity="0.06"/></filter>
</defs>
<rect x="28" y="28" width="1224" height="504" rx="26" fill="{card_fill}" filter="url(#cardShadow)"/>
<g clip-path="url(#cardClip)">
<g transform="{bulb_transform}">
<path d="{bulb_d}" fill="{bulb_stops[1]}" filter="url(#bulbShadow1)"/>
<path d="{bulb_d}" fill="{bulb_stops[0]}" filter="url(#bulbShadow2)"/>
<path d="{bulb_d}" fill="url(#bulbGrad)"/>
<g clip-path="url(#bulbClip)"><path d="{bulb_d}" transform="translate(3.4 3.4)" fill="none" stroke="#FFFFFF" stroke-width="5.5" opacity="0.88"/></g>
</g>
{capsules}
{left_bars()}
{middle_tomorrow()}
<rect x="{plaque["rect"]["x"]}" y="{plaque["rect"]["y"]}" width="{plaque["rect"]["width"]}" height="{plaque["rect"]["height"]}" rx="{plaque["rx"]}" fill="{plaque_fill}" stroke="{plaque_stroke}" stroke-width="1.5"/>
{pin_path}
</g>
<text x="{logo_text_x:.1f}" y="{logo_baseline:.1f}" font-family="Roboto" font-weight="900" font-size="{covers["logo_font_size"]}" letter-spacing="-1.6"><tspan fill="{palette["state_on"]}">Svitlo</tspan><tspan fill="{palette["state_off"]}">Sk</tspan></text>
<text x="{title["x"]}" y="{title["baseline"]}" font-family="Open Sans" font-weight="800" font-size="{title["font"]}" letter-spacing="{title["tracking"]}" fill="{palette["state_off"]}">{esc(texts["cover_title"])}</text>
<text x="{plaque["text"]["x"]}" y="{plaque["text"]["y"]}" font-family="Open Sans" font-weight="800" font-size="{plaque["font"]}" letter-spacing="-0.2" fill="{palette["state_off"]}">{esc(texts["community"])}</text>
</svg>
<img class="logo-img" src="{asset_uri("assets/icon-dark.png", design_dir)}"/>
<div class="badge"><div class="seg-left"><span class="bar" style="background:{palette["secondary"] if is_tomorrow else palette["state_on"]}"></span><span class="date">{esc(date_label)}</span></div><div class="seg-right"><span class="wd" style="color:{palette["secondary"] if is_tomorrow else palette["state_on"]}">{esc(weekday)}</span></div></div>
</div>
</body></html>"""
    return html_doc


def render_cover(
    variant: str,
    target: date,
    design_dir: Path = DESIGN_DIR,
) -> Image.Image:
    """Render a journal cover (``today`` or ``tomorrow``) to an RGB image."""
    if variant not in {"today", "tomorrow"}:
        raise ValueError(f"unknown cover variant: {variant}")
    verify_design_manifest(design_dir)
    design = load_design(design_dir)
    html_doc = build_cover_html(design, variant, target, design_dir)
    return screenshot_html(html_doc, 1280, 560)
