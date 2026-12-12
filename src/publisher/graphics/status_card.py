"""Service status card renderer (TZ sections 4.1, 4.4).

Draft geometry pending owner approval of rendered samples; values follow
the approved design palette/typography. The card is redrawn only when the
monitoring state or restriction list changes; the update timestamp lives
in the Telegram caption, not in the image.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import segno
from PIL import Image, ImageDraw, ImageFont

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
    "активний": ORANGE,
    "дані уточнюються": MUTED,
    "тимчасово недоступні": GRAPHITE,
}


@dataclass(frozen=True)
class StatusCardSpec:
    """Draft status-card geometry (to be fixed in design.json after approval)."""

    width: int = 1280
    height: int = 400
    inset: int = 28
    card_radius: int = 24
    accent_width: int = 10
    qr_frame: int = 232
    qr_code: int = 188
    qr_icon_size: int = 42
    qr_label: str = "SvitloSk"


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS_DIR / name), size=size)


def _qr_image(spec: StatusCardSpec) -> Image.Image:
    """Render the SvitloSk QR code (error level H, no border; frame adds quiet zone)."""
    matrix = segno.make(QR_URL, error="h").matrix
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
    spec: StatusCardSpec = StatusCardSpec(),
) -> Image.Image:
    """Render the status card deterministically (same inputs, same pixels)."""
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
        fill=ORANGE if state_label == "активний" else GRAPHITE,
    )
    left_x = bar_x0 + spec.accent_width + 36

    eyebrow_font = _font("OpenSans-Bold.ttf", 26)
    state_font = _font("Roboto-Bold.ttf", 72)
    body_font = _font("OpenSans-Regular.ttf", 30)
    small_font = _font("Roboto-Medium.ttf", 19)

    draw.text((left_x, inset + 28), "ЖУРНАЛ ЗНЕСТРУМЛЕНЬ SVITLOSK", font=eyebrow_font, fill=MUTED)

    dot_color = STATE_DOT_COLORS.get(state_label, GRAPHITE)
    dot_y = inset + 76
    draw.ellipse((left_x, dot_y, left_x + 30, dot_y + 30), fill=dot_color)
    draw.text((left_x + 48, dot_y - 20), state_label, font=state_font, fill=GRAPHITE)

    y = dot_y + 90
    shown = restrictions[:3]
    for restriction in shown:
        draw.text((left_x, y), f"— {restriction}", font=body_font, fill=BODY)
        y += 42
    if len(restrictions) > 3:
        draw.text((left_x, y), "— та інші", font=body_font, fill=BODY)
        y += 42

    system_id = created_at.strftime("SvitloSk · %d.%m.%Y, %H:%M")
    draw.text((left_x, spec.height - inset - 38), system_id, font=small_font, fill=MUTED)

    # QR block on the right: framed code with quiet zone + short label.
    frame = spec.qr_frame
    frame_x0 = spec.width - inset - frame - 36
    frame_y0 = inset + 28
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
    label_font = _font("Roboto-Bold.ttf", 24)
    label_width = draw.textlength(spec.qr_label, font=label_font)
    label_x = frame_x0 + (frame - label_width) / 2
    draw.text((label_x, frame_y0 + frame + 8), spec.qr_label, font=label_font, fill=GRAPHITE)
    return image


def save_status_card(
    path: Path,
    *,
    state_label: str,
    restrictions: tuple[str, ...],
    created_at: datetime,
    spec: StatusCardSpec = StatusCardSpec(),
) -> Path:
    """Render and save the status card as PNG RGB without alpha."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image = render_status_card(
        state_label=state_label, restrictions=restrictions, created_at=created_at, spec=spec
    )
    image.save(path, format="PNG")
    return path
