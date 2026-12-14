"""Facebook GPV carousel renderer (TZ section 4.3; design 1.8 candidate).

Four square 1440x1440 cards per date: cover with QR, then three queue
pages of four subqueues. Ported from the owner's prototype
(``tmp/facebook-carousel``, DESIGN-BRIEF v0.6) under publisher norms:
embedded design fonts (no system fallbacks), canonical legend texts,
date words without «року», fixed ``created_at`` (system id line),
publisher QR with centre icon and a decode gate, assets only from the
design package, input is the already-validated ``GpvSlice`` model and
the same rendering gates as the Telegram GPV (waiting / unparsed /
grid mismatch / >6 periods refuse). All four cards are screenshotted
in one browser process.
"""

from __future__ import annotations

import base64
import io
import math
from datetime import date, datetime
from pathlib import Path
from typing import Any

import segno
from PIL import Image, ImageDraw

from publisher.graphics.cover import _text_width
from publisher.graphics.design import (
    DESIGN_DIR,
    GraphicsRefused,
    asset_uri,
    decode_qr_from_image,
    esc,
    fonts_css,
    load_design,
    verify_design_manifest,
)
from publisher.graphics.gpv import check_renderable
from publisher.graphics.render import screenshot_htmls
from publisher.model import GpvSlice, SubQueue
from publisher.timectx import KYIV

CARD_GROUPS = (
    ("1.1", "1.2", "2.1", "2.2"),
    ("3.1", "3.2", "4.1", "4.2"),
    ("5.1", "5.2", "6.1", "6.2"),
)


def _qr_image_uri(url: str, code_size: int, design_dir: Path) -> str:
    """Raster QR (NEAREST upscale, centre icon) as a PNG data URI.

    Mirrors the status-card QR: the SVG rounded-module QR does not
    reliably decode with zxing at these sizes, the raster one does.
    """
    matrix = segno.make(url, error="h").matrix
    size = len(matrix)
    small = Image.new("L", (size, size), 255)
    pixels = small.load()
    assert pixels is not None
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                pixels[x, y] = 0
    code = small.resize((code_size, code_size), Image.Resampling.NEAREST).convert("RGB")
    icon_path = design_dir / "assets" / "icon-cutout-orange.png"
    icon_size = int(code_size * 0.25)
    if icon_path.exists() and icon_size > 0:
        icon = (
            Image.open(icon_path)
            .convert("RGBA")
            .resize((icon_size, icon_size), Image.Resampling.LANCZOS)
        )
        draw = ImageDraw.Draw(code)
        cx = code_size // 2
        half = icon_size // 2 + 6
        draw.rounded_rectangle(
            (cx - half, cx - half, cx + half, cx + half), radius=8, fill=(255, 255, 255)
        )
        code.paste(icon, (cx - icon_size // 2, cx - icon_size // 2), icon)
    buffer = io.BytesIO()
    code.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _bulb_path(design_dir: Path) -> str:
    import re

    svg = (design_dir / "assets" / "etalon-bulb-path.svg").read_text(encoding="utf-8")
    match = re.search(r'<path[^>]*\bd="([^"]+)"', svg)
    if not match:
        raise GraphicsRefused("etalon bulb path not found")
    return match.group(1)


def _logo(
    x: float,
    y: float,
    size: float,
    icon_uri: str,
    palette: dict[str, Any],
    *,
    neutral: bool = False,
) -> str:
    visible = size * 0.9023
    font = size * 0.98
    cap = font * 0.711
    offset = size + visible * 0.19 - size * 0.0488
    cy = y + size / 2
    first = palette["secondary"] if neutral else palette["state_on"]
    return (
        f'<image x="{x}" y="{y}" width="{size}" height="{size}" href="{icon_uri}"/>'
        f'<text x="{x + offset:.1f}" y="{cy + cap / 2:.1f}" font-family="Roboto" '
        f'font-size="{font:.1f}" font-weight="900" letter-spacing="-1.6">'
        f'<tspan fill="{first}">Svitlo</tspan><tspan fill="{palette["state_off"]}">Sk</tspan></text>'
    )


def _date_badge(
    *,
    date_text: str,
    weekday: str,
    x: int,
    y: int,
    width: int,
    height: int,
    date_font: int,
    weekday_font: int,
    weekday_tracking: float,
    date_x_offset: int,
    segment_padding: int,
    date_width: float,
    forecast: bool,
    palette: dict[str, Any],
) -> str:
    """Date badge mirroring the Facebook cover: measured segments, centred lines."""
    border = palette["tomorrow_card_border"] if forecast else "#E2D9C9"
    divider_x = x + date_x_offset + date_width + segment_padding
    weekday_center = (divider_x + 12 + x + width - 16) / 2
    center_y = y + height / 2
    return (
        f'<g><rect x="{x}" y="{y}" width="{width}" height="{height}" rx="20" fill="#FFFFFF" '
        f'stroke="{border}" stroke-width="2"/>'
        f'<rect x="{x}" y="{y + 12}" width="9" height="{height - 24}" rx="4.5" fill="{palette["state_on"]}"/>'
        f'<text x="{x + date_x_offset}" y="{center_y:.1f}" dominant-baseline="central" font-family="Roboto" '
        f'font-size="{date_font}" font-weight="900" fill="{palette["state_off"]}">{esc(date_text)}</text>'
        f'<line x1="{divider_x:.1f}" y1="{y + 18}" x2="{divider_x:.1f}" y2="{y + height - 18}" '
        f'stroke="#E2D9C9" stroke-width="2"/>'
        f'<text x="{weekday_center:.1f}" y="{center_y:.1f}" dominant-baseline="central" text-anchor="middle" '
        f'font-family="Open Sans" font-size="{weekday_font}" font-weight="800" '
        f'letter-spacing="{weekday_tracking}" fill="{palette["state_on"]}">{esc(weekday)}</text></g>'
    )


def _defs(palette: dict[str, Any]) -> str:
    grad = palette["cover_tomorrow_gradient"]
    return f"""<defs>
<filter id="shadow" x="-8%" y="-8%" width="116%" height="120%">
<feDropShadow dx="0" dy="5" stdDeviation="8" flood-color="#1E293B" flood-opacity=".07"/>
</filter>
<filter id="bulbShadow" x="-20%" y="-20%" width="140%" height="145%">
<feDropShadow dx="1" dy="8" stdDeviation="10" flood-color="#1E293B" flood-opacity=".16"/>
<feDropShadow dx="-2" dy="-2" stdDeviation="2" flood-color="#FFFFFF" flood-opacity=".85"/>
</filter>
<linearGradient id="bulbToday" x1=".15" y1="0" x2=".85" y2="1"><stop stop-color="#FFF9EC"/><stop offset=".38" stop-color="#F1D7AD"/><stop offset=".78" stop-color="#D7B985"/><stop offset="1" stop-color="#B99361"/></linearGradient>
<linearGradient id="bulbForecast" x1=".15" y1="0" x2=".85" y2="1"><stop stop-color="#FFFFFF"/><stop offset=".38" stop-color="#DEE7F2"/><stop offset=".78" stop-color="#B9C8DA"/><stop offset="1" stop-color="#879DB8"/></linearGradient>
<linearGradient id="pageGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{grad[0]}"/><stop offset="1" stop-color="{grad[1]}"/></linearGradient>
</defs>"""


def _bulb_motif(
    path_d: str,
    forecast: bool,
    cfg: dict[str, Any],
    palette: dict[str, Any],
    canvas_fill: str | None = None,
) -> str:
    """Bulb with calibration bezel and PCB traces (prototype artwork, brief §4).

    Coordinates are authored around the prototype origin (1080, 705);
    ``cx``/``cy`` place the motif and ``motif_scale`` scales the whole
    artwork (the ``scale`` key only sizes the bulb silhouette itself).
    """
    cx, cy, scale = int(cfg["cx"]), int(cfg["cy"]), float(cfg["scale"])
    origin_x, origin_y = int(cfg.get("origin_cx", 1080)), int(cfg.get("origin_cy", 705))
    motif_scale = float(cfg.get("motif_scale", 1.0))
    bulb_fill = "bulbForecast" if forecast else "bulbToday"
    structural = palette["secondary"] if forecast else palette["state_off"]
    accent = palette["secondary"] if forecast else palette["state_on"]
    canvas = canvas_fill or (
        palette["cover_tomorrow_gradient"][0] if forecast else palette["canvas"]
    )
    ring_cy = int(cfg["ring_cy_offset"])
    ring_radius = int(cfg["ring_radius"])
    secondary_radius = int(cfg["secondary_radius"])
    occupied_angles = (22, 45, 135, 149, 168, 208, 233, 252, 291, 318, 341, 352)
    trace_round = 'stroke-linecap="round" stroke-linejoin="round"'
    parts = [f'<g transform="translate({cx},{cy}) scale({motif_scale})"><g aria-hidden="true">']

    def sprawl_run(points: list[tuple[float, float]]) -> str:
        d = "M " + " L ".join(f"{x - origin_x:.1f} {y - origin_y:.1f}" for x, y in points)
        return (
            f'<path d="{d}" fill="none" stroke="{structural}" stroke-opacity=".5" '
            f'stroke-width="2.5" {trace_round}/>'
        )

    def sprawl_via(x: float, y: float, r: float) -> str:
        return (
            f'<circle cx="{x - origin_x:.1f}" cy="{y - origin_y:.1f}" r="{r}" fill="{canvas}" '
            f'stroke="{structural}" stroke-width="{2 if r >= 6 else 1.7}"/>'
            f'<circle cx="{x - origin_x:.1f}" cy="{y - origin_y:.1f}" r="{1.5 if r < 6 else 2.4}" fill="{accent}"/>'
        )

    def sprawl_dot(x: float, y: float) -> str:
        return f'<circle cx="{x - origin_x:.1f}" cy="{y - origin_y:.1f}" r="2.2" fill="{accent}"/>'

    parts.append(
        "".join(
            [
                sprawl_run([(864, 361), (812, 309), (748, 309), (700, 261), (700, 225)]),
                sprawl_run([(700, 225), (640, 225), (600, 185), (560, 185)]),
                sprawl_via(560, 185, 5),
                sprawl_run([(700, 225), (656, 181), (580, 181), (580, 130)]),
                sprawl_via(580, 130, 4.5),
                sprawl_dot(700, 225),
                sprawl_run([(986, 340), (950, 304), (950, 250)]),
                sprawl_run([(950, 250), (900, 200), (860, 200)]),
                sprawl_via(860, 200, 5),
                sprawl_run([(950, 250), (950, 185)]),
                sprawl_via(950, 185, 4),
                sprawl_dot(950, 250),
                sprawl_run([(773, 467), (729, 511), (660, 511)]),
                sprawl_run([(660, 511), (616, 467), (556, 467)]),
                sprawl_via(556, 467, 5),
                sprawl_run([(660, 511), (620, 551), (560, 551)]),
                sprawl_dot(560, 551),
                sprawl_dot(660, 511),
                sprawl_run([(1183, 342), (1183, 296), (1139, 252), (1078, 252)]),
                sprawl_via(1078, 252, 4.5),
                sprawl_run([(1315, 392), (1271, 348), (1271, 290), (1307, 254), (1360, 254)]),
                sprawl_via(1360, 254, 4.5),
                sprawl_run([(803, 796), (754, 747), (695, 747)]),
                sprawl_run([(695, 747), (650, 702), (575, 702)]),
                sprawl_via(575, 702, 5),
                sprawl_run([(695, 747), (630, 747)]),
                sprawl_dot(630, 747),
                sprawl_dot(695, 747),
            ]
        )
    )

    for radius, color, opacity, width in (
        (ring_radius, structural, 0.74, 2.4),
        (secondary_radius, accent, 0.64, 1.7),
    ):
        start, end = 135, 405
        x1 = radius * math.cos(math.radians(start))
        y1 = ring_cy + radius * math.sin(math.radians(start))
        x2 = radius * math.cos(math.radians(end))
        y2 = ring_cy + radius * math.sin(math.radians(end))
        parts.append(
            f'<path d="M {x1:.2f} {y1:.2f} A {radius} {radius} 0 1 1 {x2:.2f} {y2:.2f}" '
            f'fill="none" stroke="{color}" stroke-opacity="{opacity}" stroke-width="{width}" '
            'stroke-linecap="round"/>'
        )
    for degree in range(0, 360, 10):
        if 45 <= degree <= 135:
            continue
        if any(min((degree - a) % 360, (a - degree) % 360) <= 7 for a in occupied_angles):
            continue
        angle = math.radians(degree)
        major = degree % 30 == 0
        inner = ring_radius + 5 if major else ring_radius + 7
        outer = ring_radius + (19 if major else 13)
        x1, y1 = inner * math.cos(angle), ring_cy + inner * math.sin(angle)
        x2, y2 = outer * math.cos(angle), ring_cy + outer * math.sin(angle)
        parts.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{structural}" stroke-opacity="{0.62 if major else 0.36}" '
            f'stroke-width="{2 if major else 1.35}" stroke-linecap="round"/>'
        )
    hub = secondary_radius - 1
    parts.append(
        f'<path d="M {hub + 8} {ring_cy} L {hub} {ring_cy - 8} L {hub - 8} {ring_cy} '
        f'L {hub} {ring_cy + 8} Z" fill="{canvas}" stroke="{structural}" stroke-width="1.8"/>'
        f'<circle cx="{hub}" cy="{ring_cy}" r="2.2" fill="{accent}"/>'
    )
    parts.append(
        f'<rect x="{-hub - 7}" y="{ring_cy - 7}" width="14" height="14" rx="3" '
        f'fill="{canvas}" stroke="{structural}" stroke-width="1.8"/>'
        f'<circle cx="{-hub}" cy="{ring_cy}" r="2.2" fill="{accent}"/>'
    )
    parts.append(
        f'<circle cx="0" cy="{ring_cy - hub}" r="6.5" fill="{canvas}" '
        f'stroke="{structural}" stroke-width="1.8"/>'
        f'<circle cx="0" cy="{ring_cy - hub}" r="2.2" fill="{accent}"/>'
    )

    trace = f'fill="none" stroke="{structural}" stroke-opacity=".82" stroke-width="2.5" '
    elements: list[tuple[int, str, list[tuple[float, float, float]], str]] = [
        (
            22,
            "M 0 0 L 16 0 L 27 -11 L 43 -11",
            [(43, -11, 6.5)],
            f'<circle cx="16" cy="0" r="2.2" fill="{accent}"/>',
        ),
        (
            45,
            "M 0 0 L 19 0 M 29 0 L 42 0",
            [(42, 0, 5.5)],
            f'<path d="M 22 -7 V 7 M 26 -7 V 7" stroke="{accent}" stroke-opacity=".85" stroke-width="2.4" stroke-linecap="round"/>',
        ),
        (
            135,
            "M 0 0 L 18 0 L 29 11 L 43 11",
            [(53, 11, 5)],
            f'<rect x="45" y="3" width="19" height="16" rx="3" fill="{canvas}" stroke="{structural}" stroke-width="2"/>'
            f'<path d="M 50 7 H 59 M 50 11 H 59 M 50 15 H 56" stroke="{accent}" stroke-opacity=".82" stroke-width="1.5" stroke-linecap="round"/>'
            f'<path d="M 48 0 V 3 M 54 0 V 3 M 60 0 V 3" stroke="{structural}" stroke-width="1.5" stroke-linecap="round"/>',
        ),
        (
            149,
            "M 0 0 L 31 0 M 12 0 L 12 -11 M 21 0 L 21 9",
            [(31, 0, 6), (12, -11, 4.5), (21, 9, 4)],
            "",
        ),
        (208, "M 0 0 L 8 0 L 13 -7 L 22 7 L 31 -7 L 40 7 L 45 0 L 56 0", [(56, 0, 6)], ""),
        (
            233,
            "M 0 0 L 18 0 L 29 -11 L 44 -11",
            [],
            f'<rect x="46" y="-17" width="13" height="12" rx="2" fill="{canvas}" stroke="{structural}" stroke-width="2"/>'
            f'<circle cx="52.5" cy="-11" r="2.2" fill="{accent}"/>',
        ),
        (318, "M 0 0 L 14 0 L 14 -10 L 28 -10 L 28 -20 L 42 -20", [(42, -20, 5.5)], ""),
        (
            341,
            "M 0 0 L 17 0 L 28 -11 L 48 -11 M 17 0 L 27 9 L 38 9",
            [(48, -11, 7), (38, 9, 4.5)],
            "",
        ),
    ]
    for degree, d, terminals, extra in elements:
        angle = math.radians(degree)
        sx, sy = ring_radius * math.cos(angle), ring_cy + ring_radius * math.sin(angle)
        parts.append(f'<g transform="translate({sx:.2f},{sy:.2f}) rotate({degree})">')
        parts.append(f'<path d="{d}" {trace}{trace_round}/>')
        if extra:
            parts.append(extra)
        for term_x, term_y, term_r in terminals:
            parts.append(
                f'<circle cx="{term_x}" cy="{term_y}" r="{term_r}" fill="{canvas}" '
                f'stroke="{structural}" stroke-width="{2 if term_r >= 6 else 1.7}"/>'
                f'<circle cx="{term_x}" cy="{term_y}" r="{1.5 if term_r < 6 else 2.4}" fill="{accent}"/>'
            )
        parts.append("</g>")

    sat_trace = f'fill="none" stroke="{structural}" stroke-opacity=".68" stroke-width="2" '
    satellites: list[tuple[int, str]] = [
        (
            168,
            f'<path d="M 0 0 L 13 0 L 13 4 M 7 4 H 19 M 9 9 H 17 M 11 14 H 15" {sat_trace}{trace_round}/>',
        ),
        (
            252,
            f'<path d="M 0 0 L 5 0 M 21 0 L 17 6.9 L 9 6.9 L 5 0 L 9 -6.9 L 17 -6.9 Z" {sat_trace}{trace_round}/>'
            f'<circle cx="13" cy="0" r="2.2" fill="{accent}"/>',
        ),
        (
            291,
            f'<path d="M 0 0 L 8 0 L 14 -7" {sat_trace}{trace_round}/>'
            f'<circle cx="8" cy="0" r="3.5" fill="{canvas}" stroke="{structural}" stroke-width="1.7"/>'
            f'<circle cx="8" cy="0" r="1.4" fill="{accent}"/>'
            f'<circle cx="14" cy="-7" r="5" fill="{canvas}" stroke="{structural}" stroke-width="1.8"/>'
            f'<circle cx="14" cy="-7" r="1.8" fill="{accent}"/>',
        ),
        (
            352,
            f'<path d="M 0 0 L 12 0" {sat_trace}{trace_round}/>'
            f'<rect x="12" y="-6" width="11" height="11" rx="2" fill="{canvas}" stroke="{structural}" stroke-width="1.8"/>'
            f'<circle cx="17.5" cy="0" r="2" fill="{accent}"/>',
        ),
    ]
    for degree, body in satellites:
        angle = math.radians(degree)
        sx, sy = ring_radius * math.cos(angle), ring_cy + ring_radius * math.sin(angle)
        parts.append(f'<g transform="translate({sx:.2f},{sy:.2f}) rotate({degree})">{body}</g>')
    parts.append("</g>")
    parts.append(
        f'<g transform="scale({scale})" filter="url(#bulbShadow)">'
        f'<path d="{path_d}" fill="url(#{bulb_fill})" '
        f'stroke="{"#FFFFFF" if forecast else "#FFF9EF"}" stroke-opacity=".92" '
        f'stroke-width="5" fill-rule="evenodd"/></g></g>'
    )
    return "".join(parts)


def _duration_label(grid_48: str) -> str:
    hours = grid_48.count("0") * 0.5
    text = str(int(hours)) if hours == int(hours) else f"{hours:.1f}".replace(".", ",")
    return f"−{text} год"


def _dial(
    cx: float, cy: float, subqueue: SubQueue, dial_cfg: dict[str, Any], palette: dict[str, Any]
) -> str:
    r_mid = float(dial_cfg["radius_mid"])
    cap_len = float(dial_cfg["capsule_length"])
    thickness = float(dial_cfg["capsule_thickness"])
    parts = [
        f'<circle cx="{cx}" cy="{cy}" r="{r_mid}" fill="none" '
        f'stroke="{palette["dial_track"]}" stroke-width="{cap_len}"/>'
    ]
    for index, bit in enumerate(subqueue.grid_48):
        angle = 90 + (index + 0.5) * 7.5
        color = palette["state_on"] if bit == "1" else palette["state_off"]
        parts.append(
            f'<rect x="{r_mid - cap_len / 2:.2f}" y="{-thickness / 2:.2f}" width="{cap_len}" '
            f'height="{thickness}" rx="{thickness / 2}" fill="{color}" '
            f'transform="translate({cx:.1f},{cy:.1f}) rotate({angle:.2f})"/>'
        )
    for hour in dial_cfg["scale_hours"]:
        angle = math.radians(90 + hour * 15)
        x1 = cx + float(dial_cfg["tick_inner"]) * math.cos(angle)
        y1 = cy + float(dial_cfg["tick_inner"]) * math.sin(angle)
        x2 = cx + float(dial_cfg["tick_outer"]) * math.cos(angle)
        y2 = cy + float(dial_cfg["tick_outer"]) * math.sin(angle)
        lx = cx + float(dial_cfg["label_radius"]) * math.cos(angle)
        ly = cy + float(dial_cfg["label_radius"]) * math.sin(angle)
        cardinal = hour in (0, 6, 12, 18)
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{palette["state_off"] if cardinal else palette["secondary"]}" '
            f'stroke-width="{2.2 if cardinal else 1.5}" stroke-linecap="round"/>'
        )
        parts.append(
            f'<text x="{lx:.1f}" y="{ly:.1f}" dy=".35em" text-anchor="middle" font-family="Roboto" '
            f'font-size="{dial_cfg["major_font"] if cardinal else dial_cfg["minor_font"]}" '
            f'font-weight="{900 if cardinal else 700}" '
            f'fill="{palette["state_off"] if cardinal else palette["secondary"]}">{hour}</text>'
        )
    has_outages = "0" in subqueue.grid_48
    queue_color = palette["state_off"] if has_outages else palette["state_on"]
    parts.append(
        f'<text x="{cx}" y="{cy - 6}" text-anchor="middle" font-family="Roboto" '
        f'font-size="{dial_cfg["queue_font"]}" font-weight="900" fill="{queue_color}">{esc(subqueue.queue_id)}</text>'
    )
    parts.append(
        f'<text x="{cx}" y="{cy + 34}" text-anchor="middle" font-family="Open Sans" '
        f'font-size="{dial_cfg["duration_font"]}" font-weight="700" fill="{palette["secondary"]}">'
        f"{esc(_duration_label(subqueue.grid_48))}</text>"
    )
    return "".join(parts)


def _queue_card(
    x: int,
    y: int,
    subqueue: SubQueue,
    *,
    forecast: bool,
    page_cfg: dict[str, Any],
    palette: dict[str, Any],
) -> str:
    card = page_cfg["card"]
    width, height = int(card["width"]), int(card["height"])
    dial_cfg = page_cfg["dial"]
    col = page_cfg["interval_column"]
    card_border = palette["tomorrow_card_border"] if forecast else palette["card_border"]
    chip_bg = palette["tomorrow_chip_bg"] if forecast else palette["chip_bg"]
    chip_border = palette["tomorrow_card_border"] if forecast else palette["chip_border"]
    parts = [
        f'<g filter="url(#shadow)"><rect x="{x}" y="{y}" width="{width}" height="{height}" '
        f'rx="{card["rx"]}" fill="#FFFFFF" stroke="{card_border}" stroke-width="2"/></g>'
    ]
    has_outages = len(subqueue.intervals) > 0
    if not has_outages:
        inset = palette["tomorrow_inset_bg"] if forecast else palette["warm_inset"]
        none_border = palette["tomorrow_none_border"] if forecast else palette["chip_none_border"]
        parts.append(
            f'<rect x="{x + 10}" y="{y + 10}" width="{width - 20}" height="{height - 20}" rx="20" '
            f'fill="{inset}" stroke="{none_border}" stroke-width="2"/>'
        )
    cx = x + int(dial_cfg["center_offset"]["x"])
    cy = y + height / 2
    parts.append(_dial(cx, cy, subqueue, dial_cfg, palette))
    col_x = x + int(col["x_offset"])
    pill_w = int(col["pill_width"])
    ph = int(col["pill_height"])
    gap = int(col["pill_gap"])
    header_font = col["header"]["font"]
    if not has_outages:
        none_bg = palette["tomorrow_none_bg"] if forecast else palette["chip_none_bg"]
        none_border = palette["tomorrow_none_border"] if forecast else palette["chip_none_border"]
        text_color = palette["secondary"] if forecast else palette["warm_text"]
        parts.append(
            f'<text x="{col_x + 4}" y="{cy - 44}" font-family="Open Sans" font-size="{header_font}" '
            f'font-weight="700" letter-spacing="1" fill="{palette["secondary"]}">{esc(col["header"]["text"])}</text>'
        )
        parts.append(
            f'<rect x="{col_x}" y="{cy - 20}" width="{pill_w}" height="{ph}" rx="15" fill="{none_bg}" '
            f'stroke="{none_border}" stroke-width="2"/>'
            f'<circle cx="{col_x + 27}" cy="{cy - 20 + ph / 2}" r="6" fill="{palette["state_on"]}"/>'
        )
        parts.append(
            f'<text x="{col_x + 143}" y="{cy - 20 + 33}" text-anchor="middle" font-family="Open Sans" '
            f'font-size="{col["none_pill"]["font"]}" font-weight="800" fill="{text_color}">Без відключень</text>'
        )
    else:
        labels = [f"{iv.start}–{iv.end}" for iv in subqueue.intervals]
        block_h = 28 + len(labels) * ph + (len(labels) - 1) * gap
        head_y = cy - block_h / 2 + 16
        parts.append(
            f'<text x="{col_x + 4}" y="{head_y:.1f}" font-family="Open Sans" font-size="{header_font}" '
            f'font-weight="700" letter-spacing="1" fill="{palette["secondary"]}">{esc(col["header"]["text"])}</text>'
        )
        start_y = head_y + 18
        for i, label in enumerate(labels):
            py = start_y + i * (ph + gap)
            parts.append(
                f'<rect x="{col_x}" y="{py:.1f}" width="{pill_w}" height="{ph}" rx="15" fill="{chip_bg}" '
                f'stroke="{chip_border}" stroke-width="1.5"/>'
                f'<circle cx="{col_x + 27}" cy="{py + ph / 2:.1f}" r="5.5" fill="{palette["state_off"]}"/>'
            )
            parts.append(
                f'<text x="{col_x + 141}" y="{py + 34:.1f}" text-anchor="middle" font-family="Roboto" '
                f'font-size="{col["pill_font"]}" font-weight="700" fill="{palette["state_off"]}">{esc(label)}</text>'
            )
    return "".join(parts)


def _split_two(text: str) -> tuple[str, str]:
    words = text.split()
    if len(words) < 2:
        return text, ""
    return " ".join(words[:2]), " ".join(words[2:])


def _cover_html(
    model: GpvSlice,
    *,
    target: date,
    forecast: bool,
    created_at: datetime,
    design: dict[str, Any],
    design_dir: Path,
) -> str:
    palette = design["palette"]
    texts = design["texts"]
    cfg = design["facebook_carousel"]["cover"]
    qr_cfg = design["qr"]
    month_name = texts["months_genitive"][target.month - 1]
    weekday = texts["weekdays_upper"][target.weekday()]
    date_words = f"{target.day} {month_name} {target.year}"
    badge = cfg["date_badge"]
    icon_uri = asset_uri("assets/icon-dark.png", design_dir)
    bg_fill = "url(#pageGrad)" if forecast else palette["canvas"]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="1440" viewBox="0 0 1440 1440">'
        f'{_defs(palette)}<rect width="1440" height="1440" fill="{bg_fill}"/>',
        _logo(
            int(cfg["logo"]["x"]),
            int(cfg["logo"]["y"]),
            int(cfg["logo"]["size"]),
            icon_uri,
            palette,
        ),
        _date_badge(
            date_text=date_words,
            weekday=weekday,
            x=int(badge["x"]),
            y=int(badge["y"]),
            width=int(badge["width"]),
            height=int(badge["height"]),
            date_font=int(badge["date_font"]),
            weekday_font=int(badge["weekday_font"]),
            weekday_tracking=float(badge["weekday_tracking"]),
            date_x_offset=int(badge["date_x_offset"]),
            segment_padding=int(badge["segment_padding"]),
            date_width=_text_width(
                date_words, "Roboto-Black.ttf", float(badge["date_font"]), design_dir
            ),
            forecast=forecast,
            palette=palette,
        ),
        _bulb_motif(_bulb_path(design_dir), forecast, cfg["bulb_motif"], palette),
    ]
    badge_cfg = cfg["status_badge"]
    badge_w = int(badge_cfg["forecast_width"]) if forecast else int(badge_cfg["today_width"])
    status_text = badge_cfg["text_forecast"] if forecast else badge_cfg["text_today"]
    badge_fill = palette["tomorrow_chip_bg"] if forecast else palette["warm_bg"]
    badge_stroke = palette["tomorrow_card_border"] if forecast else palette["warm_border"]
    parts.append(
        f'<rect x="{badge_cfg["x"]}" y="{badge_cfg["y"]}" width="{badge_w}" height="{badge_cfg["height"]}" '
        f'rx="{badge_cfg["rx"]}" fill="{badge_fill}" stroke="{badge_stroke}" stroke-width="2"/>'
        f'<circle cx="{badge_cfg["dot_cx"]}" cy="{badge_cfg["y"] + badge_cfg["height"] // 2}" '
        f'r="{badge_cfg["dot_r"]}" fill="{palette["state_on"]}"/>'
        f'<text x="{badge_cfg["text_x"]}" y="{badge_cfg["text_y"]}" font-family="Open Sans" '
        f'font-size="{badge_cfg["font"]}" font-weight="800" letter-spacing="{badge_cfg["tracking"]}" '
        f'fill="{palette["warm_text"]}">{esc(status_text)}</text>'
    )
    title_cfg = cfg["title"]
    title_1, title_2 = _split_two(texts["gpv_title"])
    parts.append(
        f'<text x="{title_cfg["x"]}" y="{title_cfg["lines_y"][0]}" font-family="Open Sans" '
        f'font-size="{title_cfg["font"]}" font-weight="800" letter-spacing="{title_cfg["tracking"]}" '
        f'fill="{palette["state_off"]}">{esc(title_1)}</text>'
        f'<text x="{title_cfg["x"]}" y="{title_cfg["lines_y"][1]}" font-family="Open Sans" '
        f'font-size="{title_cfg["font"]}" font-weight="800" letter-spacing="{title_cfg["tracking"]}" '
        f'fill="{palette["state_off"]}">{esc(title_2)}</text>'
    )
    comm_cfg = cfg["community"]
    comm_1, comm_2 = _split_two(texts["community"])
    parts.append(
        f'<text x="{comm_cfg["x"]}" y="{comm_cfg["lines_y"][0]}" font-family="Open Sans" '
        f'font-size="{comm_cfg["font"]}" font-weight="700" fill="{palette["state_off"]}">{esc(comm_1)}</text>'
        f'<text x="{comm_cfg["x"]}" y="{comm_cfg["lines_y"][1]}" font-family="Open Sans" '
        f'font-size="{comm_cfg["font"]}" font-weight="700" fill="{palette["state_off"]}">{esc(comm_2)}</text>'
    )
    hint = cfg["hint_card"]
    parts.append(
        f'<rect x="{hint["rect"]["x"]}" y="{hint["rect"]["y"]}" width="{hint["rect"]["width"]}" '
        f'height="{hint["rect"]["height"]}" rx="{hint["rx"]}" fill="#FFFFFF" '
        f'stroke="{palette["card_border"]}" stroke-width="2" filter="url(#shadow)"/>'
        f'<text x="{hint["title"]["x"]}" y="{hint["title"]["y"]}" font-family="Open Sans" '
        f'font-size="{hint["title"]["font"]}" font-weight="800" fill="{palette["state_off"]}">Усі 12 підчерг — у цій каруселі</text>'
        f'<text x="{hint["sub"]["x"]}" y="{hint["sub"]["y"]}" font-family="Open Sans" '
        f'font-size="{hint["sub"]["font"]}" font-weight="600" fill="{palette["secondary"]}">Гортайте, щоб знайти свою · 3 сторінки графіка</text>'
    )
    qr_block_cfg = cfg["qr_block"]
    frame_cfg = qr_block_cfg["frame"]
    frame_w = int(frame_cfg["size"])
    code_size = int(frame_cfg["code"])
    qr_x = int(frame_cfg["x"])
    qr_y = int(frame_cfg["y"])
    qr_pad = (frame_w - code_size) // 2
    qr_uri = _qr_image_uri(str(qr_cfg["url"]), code_size, design_dir)
    qr_block = cfg["qr_block"]
    parts.append(
        f'<text x="{qr_block["label_x"]}" y="{qr_block["title_y"]}" text-anchor="end" font-family="Open Sans" '
        f'font-size="{qr_block["title_font"]}" font-weight="800" fill="{palette["state_off"]}">Відкрити SvitloSk</text>'
        f'<text x="{qr_block["label_x"]}" y="{qr_block["sub_y"][0]}" text-anchor="end" font-family="Open Sans" '
        f'font-size="{qr_block["sub_font"]}" font-weight="600" fill="{palette["secondary"]}">Актуальний графік</text>'
        f'<text x="{qr_block["label_x"]}" y="{qr_block["sub_y"][1]}" text-anchor="end" font-family="Open Sans" '
        f'font-size="{qr_block["sub_font"]}" font-weight="600" fill="{palette["secondary"]}">та оновлення</text>'
    )
    parts.append(
        f'<g transform="translate({qr_x},{qr_y})">'
        f'<rect x="0" y="0" width="{frame_w}" height="{frame_w}" rx="{qr_cfg["frame_rx"]}" fill="#FFFFFF" '
        f'stroke="{qr_cfg["frame_border"]}" stroke-width="2"/>'
        f'<image x="{qr_pad}" y="{qr_pad}" width="{code_size}" height="{code_size}" href="{qr_uri}"/></g>'
    )
    sid_cfg = cfg["system_id"]
    created_local = created_at.astimezone(KYIV)
    schedule_kind = "FORECAST" if forecast else "TODAY"
    system_id = f"ЗІБРАНО {created_local:%d.%m.%Y · %H:%M} · GPV-{schedule_kind}-{target:%Y%m%d}"
    parts.append(
        f'<line x1="{cfg["divider"]["x1"]}" y1="{cfg["divider"]["y"]}" x2="{cfg["divider"]["x2"]}" '
        f'y2="{cfg["divider"]["y"]}" stroke="{palette["card_border"]}" stroke-width="2"/>'
        f'<text x="{sid_cfg["x"]}" y="{sid_cfg["y"]}" font-family="Roboto" font-weight="500" '
        f'font-size="{sid_cfg["font"]}" letter-spacing=".35" fill="{palette["secondary"]}" opacity=".82">{esc(system_id)}</text>'
        f'<text x="{cfg["page_number"]["x"]}" y="{cfg["page_number"]["y"]}" text-anchor="end" font-family="Roboto" '
        f'font-size="{cfg["page_number"]["font"]}" font-weight="800" fill="{palette["secondary"]}">1/4</text>'
    )
    parts.append("</svg>")
    svg = "\n".join(parts)
    return _wrap_html(svg, design_dir)


def _page_html(
    model: GpvSlice,
    *,
    target: date,
    forecast: bool,
    page_index: int,
    design: dict[str, Any],
    design_dir: Path,
) -> str:
    palette = design["palette"]
    texts = design["texts"]
    cfg = design["facebook_carousel"]["page"]
    badge = cfg["date_badge"]
    weekday = texts["weekdays_upper"][target.weekday()]
    icon_uri = asset_uri("assets/icon-cutout-graphite.png", design_dir)
    bg_fill = "url(#pageGrad)" if forecast else palette["canvas"]
    queues = CARD_GROUPS[page_index]
    group_label = f"підчерги: {', '.join(queues)}."
    pill = cfg["group_pill"]
    pill_fill = palette["tomorrow_chip_bg"] if forecast else palette["warm_bg"]
    pill_stroke = palette["tomorrow_card_border"] if forecast else palette["warm_border"]
    pill_text = palette["secondary"] if forecast else palette["warm_text"]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="1440" viewBox="0 0 1440 1440">'
        f'{_defs(palette)}<rect width="1440" height="1440" fill="{bg_fill}"/>',
        _logo(
            int(cfg["logo"]["x"]),
            int(cfg["logo"]["y"]),
            int(cfg["logo"]["size"]),
            icon_uri,
            palette,
            neutral=True,
        ),
        _date_badge(
            date_text=target.strftime("%d.%m.%Y"),
            weekday=weekday,
            x=int(badge["x"]),
            y=int(badge["y"]),
            width=int(badge["width"]),
            height=int(badge["height"]),
            date_font=int(badge["date_font"]),
            weekday_font=int(badge["weekday_font"]),
            weekday_tracking=float(badge["weekday_tracking"]),
            date_x_offset=int(badge["date_x_offset"]),
            segment_padding=int(badge["segment_padding"]),
            date_width=_text_width(
                target.strftime("%d.%m.%Y"),
                "Roboto-Black.ttf",
                float(badge["date_font"]),
                design_dir,
            ),
            forecast=forecast,
            palette=palette,
        ),
        f'<text x="{cfg["title"]["x"]}" y="{cfg["title"]["y"]}" font-family="Open Sans" '
        f'font-size="{cfg["title"]["font"]}" font-weight="800" fill="{palette["state_off"]}">{esc(texts["gpv_title"])}</text>',
        f'<text x="{cfg["community"]["x"]}" y="{cfg["community"]["y"]}" font-family="Open Sans" '
        f'font-size="{cfg["community"]["font"]}" font-weight="700" fill="{palette["secondary"]}">{esc(texts["community"])}</text>',
        f'<rect x="{pill["rect"]["x"]}" y="{pill["rect"]["y"]}" width="{pill["rect"]["width"]}" '
        f'height="{pill["rect"]["height"]}" rx="{pill["rx"]}" fill="{pill_fill}" stroke="{pill_stroke}" stroke-width="1.5"/>',
        f'<text x="{pill["text"]["x"]}" y="{pill["text"]["y"]}" text-anchor="middle" font-family="Roboto" '
        f'font-size="{pill["font"]}" font-weight="800" fill="{pill_text}">{esc(group_label)}</text>',
    ]
    if forecast:
        fl = cfg["forecast_line"]
        parts.append(
            f'<text x="{fl["x"]}" y="{fl["y"]}" font-family="Open Sans" font-size="{fl["font"]}" '
            f'font-weight="800" letter-spacing="{fl["tracking"]}" fill="{palette["secondary"]}">{esc(fl["text"])}</text>'
        )
    for queue_id, (x, y) in zip(queues, cfg["grid_positions"], strict=True):
        parts.append(
            _queue_card(
                int(x),
                int(y),
                model.subqueues[queue_id],
                forecast=forecast,
                page_cfg=cfg,
                palette=palette,
            )
        )
    footer = cfg["footer"]
    sw = footer["legend_swatches"]
    divider_color = palette["tomorrow_divider"] if forecast else palette["card_border"]
    parts.append(
        f'<line x1="{footer["x1"]}" y1="{footer["divider_y"]}" x2="{footer["x2"]}" y2="{footer["divider_y"]}" '
        f'stroke="{divider_color}" stroke-width="2"/>'
        f'<rect x="{sw[0]["x"]}" y="{footer["legend_y"]}" width="32" height="18" rx="9" fill="{palette["state_on"]}"/>'
        f'<text x="{sw[0]["x"] + 44}" y="{footer["caption"]["y"]}" font-family="Open Sans" '
        f'font-size="{footer["left_font"]}" font-weight="700" fill="{palette["state_off"]}">{esc(texts["legend_left"][0])}</text>'
        f'<rect x="{sw[1]["x"]}" y="{footer["legend_y"]}" width="32" height="18" rx="9" fill="{palette["state_off"]}"/>'
        f'<text x="{sw[1]["x"] + 44}" y="{footer["caption"]["y"]}" font-family="Open Sans" '
        f'font-size="{footer["left_font"]}" font-weight="700" fill="{palette["state_off"]}">{esc(texts["legend_left"][1])}</text>'
        f'<text x="{footer["caption"]["x"]}" y="{footer["caption"]["y"]}" font-family="Open Sans" '
        f'font-size="{footer["caption"]["font"]}" fill="{palette["secondary"]}">{esc(texts["legend_right"])}</text>'
        f'<text x="{footer["page_number"]["x"]}" y="{footer["page_number"]["y"]}" text-anchor="end" font-family="Roboto" '
        f'font-size="{footer["page_number"]["font"]}" font-weight="800" fill="{palette["secondary"]}">{page_index + 2}/4</text>'
    )
    parts.append("</svg>")
    return _wrap_html("\n".join(parts), design_dir)


def _wrap_html(svg: str, design_dir: Path) -> str:
    return (
        f'<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8"><style>'
        f"{fonts_css(design_dir)}"
        f"html,body{{margin:0;padding:0;background:#E9E5DD;}}"
        f".canvas{{width:1440px;height:1440px;}}svg{{display:block;}}"
        f'</style></head><body><div class="canvas">{svg}</div></body></html>'
    )


def build_carousel_htmls(
    model: GpvSlice,
    *,
    created_at: datetime,
    design: dict[str, Any],
    design_dir: Path = DESIGN_DIR,
) -> list[str]:
    """Build the four carousel HTML documents (cover + three queue pages)."""
    check_renderable(model)
    forecast = model.key.endswith("/tomorrow")
    target = date.fromisoformat(model.date)
    docs = [
        _cover_html(
            model,
            target=target,
            forecast=forecast,
            created_at=created_at,
            design=design,
            design_dir=design_dir,
        )
    ]
    docs.extend(
        _page_html(
            model,
            target=target,
            forecast=forecast,
            page_index=i,
            design=design,
            design_dir=design_dir,
        )
        for i in range(3)
    )
    return docs


def render_facebook_carousel(
    model: GpvSlice,
    *,
    created_at: datetime,
    design_dir: Path = DESIGN_DIR,
) -> list[Image.Image]:
    """Render a full carousel (4 cards) after all gates pass (fail-closed)."""
    verify_design_manifest(design_dir)
    design = load_design(design_dir)
    docs = build_carousel_htmls(model, created_at=created_at, design=design, design_dir=design_dir)
    canvas = design["canvases"]["facebook_carousel_card"]
    images = screenshot_htmls(docs, int(canvas["width"]), int(canvas["height"]))
    decoded = decode_qr_from_image(images[0])
    if decoded != str(design["qr"]["url"]):
        raise GraphicsRefused(f"facebook carousel cover QR does not decode: {decoded!r}")
    return images
