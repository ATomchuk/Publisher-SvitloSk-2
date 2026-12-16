"""Service status card renderer (TZ sections 4.1, 4.4).

Geometry and type sizes come from ``design/design.json``
(``canvases.status_card`` + ``status_card``, design_version 1.2, approved
by the owner on 2026-12-12). The card is redrawn only when the monitoring
state or restriction list changes; the update timestamp lives in the
Telegram caption, not in the image.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import segno
from PIL import Image, ImageDraw, ImageFont

from publisher.messages import msg

REPO_ROOT = Path(__file__).resolve().parents[3]
FONTS_DIR = REPO_ROOT / "design" / "fonts"
QR_URL = "https://realtomchuk-source.github.io/SvitloSk/"

CANVAS_BG = (246, 242, 234)  # #F6F2EA
CARD_FILL = (255, 255, 255)
CARD_BORDER = (230, 223, 211)  # #E6DFD3
GRAPHITE = (30, 41, 59)  # #1E293B
ORANGE = (238, 114, 33)  # #EE7221
MUTED = (100, 116, 139)  # #64748B
BODY = (71, 85, 105)  # #475569

STATE_DOT_COLORS = {
    msg("telegram.status.state.active"): ORANGE,
    msg("telegram.status.state.clarifying"): MUTED,
    msg("telegram.status.state.unavailable"): GRAPHITE,
}


@dataclass(frozen=True)
class StatusCardSpec:
    """Status-card geometry; defaults mirror design.json (design_version 1.4)."""

    width: int = 1280
    height: int = 560
    inset: int = 28
    card_radius: int = 24
    accent_width: int = 10
    qr_frame: int = 300
    qr_code: int = 244
    qr_icon_size: int = 56
    qr_label: str = "SvitloSk"
    qr_url: str = QR_URL
    eyebrow_size: int = 30
    state_size: int = 80
    restrictions_size: int = 34
    restrictions_line_height: int = 52
    system_size: int = 21
    qr_label_size: int = 44

    @classmethod
    def from_design(cls, path: Path | None = None) -> StatusCardSpec:
        """Load geometry from design.json, falling back to defaults."""
        design_path = path or (REPO_ROOT / "design" / "design.json")
        try:
            data = json.loads(design_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        canvas = data.get("canvases", {}).get("status_card", {})
        block = data.get("status_card", {})
        qr_block = data.get("qr", {})

        def int_of(node: object, key: str, default: int) -> int:
            value = node.get(key) if isinstance(node, dict) else None
            return value if isinstance(value, int) else default

        def size_of(section: str, default: int) -> int:
            return int_of(block.get(section, {}), "size", default)

        icon_size = int_of(block.get("qr_center_icon", {}), "size", 42)
        return cls(
            width=int_of(canvas, "width", 1280),
            height=int_of(canvas, "height", 560),
            inset=int_of(canvas, "margin", 28),
            card_radius=int_of(block.get("card", {}), "radius", 24),
            accent_width=int_of(block.get("accent_bar", {}), "width", 10),
            qr_frame=int_of(block, "qr_frame", 300),
            qr_code=int_of(block, "qr_code", 244),
            qr_icon_size=icon_size or 48,
            qr_label=str(block.get("qr_label", {}).get("text", "SvitloSk")),
            qr_url=str(qr_block.get("url", QR_URL)),
            eyebrow_size=size_of("eyebrow", 30),
            state_size=size_of("state", 80),
            restrictions_size=size_of("restrictions", 34),
            restrictions_line_height=int_of(block.get("restrictions", {}), "line_height", 52),
            system_size=size_of("system_id", 21),
            qr_label_size=size_of("qr_label", 44),
        )


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS_DIR / name), size=size)


def _qr_image(spec: StatusCardSpec) -> Image.Image:
    """Render the SvitloSk QR code (error level H, no border; frame adds quiet zone)."""
    matrix = segno.make(spec.qr_url, error="h").matrix
    size = len(matrix)
    small = Image.new("L", (size, size), 255)
    pixels = small.load()
    assert pixels is not None
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                pixels[x, y] = 0
    code = small.resize((spec.qr_code, spec.qr_code), Image.Resampling.NEAREST).convert("RGB")
    # Colored bulb icon in the center (same asset family as the GPV QR).
    icon_path = REPO_ROOT / "design" / "assets" / "icon-cutout-orange.png"
    if icon_path.exists() and spec.qr_icon_size > 0:
        icon = (
            Image.open(icon_path)
            .convert("RGBA")
            .resize((spec.qr_icon_size, spec.qr_icon_size), Image.Resampling.LANCZOS)
        )
        draw = ImageDraw.Draw(code)
        cx = spec.qr_code // 2
        half = spec.qr_icon_size // 2 + 6
        draw.rounded_rectangle(
            (cx - half, cx - half, cx + half, cx + half), radius=8, fill=(255, 255, 255)
        )
        code.paste(icon, (cx - spec.qr_icon_size // 2, cx - spec.qr_icon_size // 2), icon)
    return code


def render_status_card(
    *,
    state_label: str,
    restrictions: tuple[str, ...],
    created_at: datetime,
    spec: StatusCardSpec | None = None,
) -> Image.Image:
    """Render the status card deterministically (same inputs, same pixels)."""
    spec = spec or StatusCardSpec.from_design()
    image = Image.new("RGB", (spec.width, spec.height), CANVAS_BG)
    draw = ImageDraw.Draw(image)
    inset = spec.inset
    card_box = (inset, inset, spec.width - inset, spec.height - inset)
    draw.rounded_rectangle(
        card_box, radius=spec.card_radius, fill=CARD_FILL, outline=CARD_BORDER, width=2
    )
    # Accent bar on the left edge of the card.
    bar_x0 = inset + 18
    draw.rounded_rectangle(
        (bar_x0, inset + 36, bar_x0 + spec.accent_width, spec.height - inset - 36),
        radius=spec.accent_width // 2,
        fill=ORANGE if state_label == msg("telegram.status.state.active") else GRAPHITE,
    )
    left_x = bar_x0 + spec.accent_width + 36

    eyebrow_font = _font("OpenSans-Bold.ttf", spec.eyebrow_size)
    state_font = _font("Roboto-Bold.ttf", spec.state_size)
    # Shrink the state label if it would collide with the QR frame.
    qr_frame_x0 = spec.width - inset - spec.qr_frame - 36
    state_avail = qr_frame_x0 - (left_x + 48) - 24
    state_width = draw.textlength(state_label, font=state_font)
    if state_width > state_avail and state_width > 0:
        shrunk = max(40, int(spec.state_size * state_avail / state_width))
        state_font = _font("Roboto-Bold.ttf", shrunk)
    body_font = _font("OpenSans-Regular.ttf", spec.restrictions_size)
    small_font = _font("Roboto-Medium.ttf", spec.system_size)

    draw.text((left_x, inset + 28), msg("status_card.eyebrow"), font=eyebrow_font, fill=MUTED)

    dot_color = STATE_DOT_COLORS.get(state_label, GRAPHITE)
    dot_y = inset + 132
    draw.ellipse((left_x, dot_y, left_x + 30, dot_y + 30), fill=dot_color)
    draw.text((left_x + 48, dot_y - 20), state_label, font=state_font, fill=GRAPHITE)

    y = dot_y + 96
    shown = restrictions[:3]
    for restriction in shown:
        draw.text((left_x, y), f"— {restriction}", font=body_font, fill=BODY)
        y += spec.restrictions_line_height
    if len(restrictions) > 3:
        draw.text((left_x, y), msg("status_card.restrictions_more"), font=body_font, fill=BODY)
        y += spec.restrictions_line_height

    system_id = created_at.strftime("SvitloSk · %d.%m.%Y, %H:%M")
    draw.text((left_x, spec.height - inset - 38), system_id, font=small_font, fill=MUTED)

    # QR block on the right: framed code with quiet zone + short label.
    frame = spec.qr_frame
    frame_x0 = spec.width - inset - frame - 36
    frame_y0 = inset + (spec.height - 2 * inset - frame) // 2
    draw.rounded_rectangle(
        (frame_x0, frame_y0, frame_x0 + frame, frame_y0 + frame),
        radius=18,
        fill=(255, 255, 255),
        outline=CARD_BORDER,
        width=2,
    )
    qr = _qr_image(spec)
    pad = (frame - spec.qr_code) // 2
    image.paste(qr, (frame_x0 + pad, frame_y0 + pad))
    label_font = _font("Roboto-Black.ttf", spec.qr_label_size)
    label_parts = (
        [("Svitlo", ORANGE), ("Sk", GRAPHITE)]
        if spec.qr_label == "SvitloSk"
        else [(spec.qr_label, GRAPHITE)]
    )
    label_width = sum(draw.textlength(part, font=label_font) for part, _color in label_parts)
    label_x = frame_x0 + (frame - label_width) / 2
    part_x = label_x
    for part, color in label_parts:
        draw.text((part_x, frame_y0 + frame + 10), part, font=label_font, fill=color)
        part_x += draw.textlength(part, font=label_font)
    return image


def save_status_card(
    path: Path,
    *,
    state_label: str,
    restrictions: tuple[str, ...],
    created_at: datetime,
    spec: StatusCardSpec | None = None,
) -> Path:
    """Render and save the status card as PNG RGB without alpha."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image = render_status_card(
        state_label=state_label, restrictions=restrictions, created_at=created_at, spec=spec
    )
    image.save(path, format="PNG")
    return path
