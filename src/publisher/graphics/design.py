"""Design package access: manifest verification, embedded fonts, QR (TZ 4.4)."""

from __future__ import annotations

import base64
import hashlib
import html
import json
from pathlib import Path
from typing import Any, cast

import segno
from PIL import Image

from publisher.errors import PublisherError

REPO_ROOT = Path(__file__).resolve().parents[3]
DESIGN_DIR = REPO_ROOT / "design"

FONT_FILES = {
    ("Roboto", 500): "Roboto-Medium.ttf",
    ("Roboto", 700): "Roboto-Bold.ttf",
    ("Roboto", 900): "Roboto-Black.ttf",
    ("Open Sans", 400): "OpenSans-Regular.ttf",
    ("Open Sans", 600): "OpenSans-SemiBold.ttf",
    ("Open Sans", 700): "OpenSans-Bold.ttf",
    ("Open Sans", 800): "OpenSans-ExtraBold.ttf",
}


class GraphicsRefused(PublisherError):
    """Rendering refused by a design/integrity gate (fail-closed)."""


def load_design(design_dir: Path = DESIGN_DIR) -> dict[str, Any]:
    """Load design.json from the design package."""
    return cast(
        dict[str, Any], json.loads((design_dir / "design.json").read_text(encoding="utf-8"))
    )


def verify_design_manifest(design_dir: Path = DESIGN_DIR) -> None:
    """Verify every MANIFEST.sha256 entry; refuse rendering on any mismatch."""
    manifest_path = design_dir / "MANIFEST.sha256"
    try:
        lines = manifest_path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        raise GraphicsRefused(f"design manifest unreadable: {exc}") from exc
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) != 2:
            raise GraphicsRefused("design manifest malformed line")
        expected, rel = parts
        target = design_dir / rel
        if not target.exists():
            raise GraphicsRefused(f"design asset missing: {rel}")
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != expected:
            raise GraphicsRefused(f"design asset hash mismatch: {rel}")


def _data_uri(path: Path, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def fonts_css(design_dir: Path = DESIGN_DIR) -> str:
    """Build @font-face CSS with base64-embedded design fonts (no network)."""
    rules: list[str] = []
    for (family, weight), filename in sorted(FONT_FILES.items()):
        uri = _data_uri(design_dir / "fonts" / filename, "font/ttf")
        rules.append(
            f"@font-face{{font-family:'{family}';font-weight:{weight};"
            f"src:url({uri}) format('truetype');}}"
        )
    return "\n".join(rules)


def asset_uri(rel: str, design_dir: Path = DESIGN_DIR) -> str:
    """Return a base64 data URI for a design asset (PNG)."""
    return _data_uri(design_dir / rel, "image/png")


def esc(text: str) -> str:
    """Escape text for HTML/SVG output."""
    return html.escape(text, quote=True)


def qr_svg(
    url: str,
    *,
    code_size: int,
    module_color: str = "#1E293B",
    finder_color: str = "#1E293B",
    icon_rel: str | None = None,
    icon_size: int = 0,
    design_dir: Path = DESIGN_DIR,
) -> str:
    """Render QR as SVG rects with rounded modules (design qr block)."""
    matrix = segno.make(url, error="h").matrix
    count = len(matrix)
    module = code_size / count
    gap = module * 0.07
    rx = module * 0.34
    rects: list[str] = []
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if not dark:
                continue
            fill = finder_color if _in_finder(x, y, count) else module_color
            rects.append(
                f'<rect x="{x * module + gap:.2f}" y="{y * module + gap:.2f}" '
                f'width="{module - 2 * gap:.2f}" height="{module - 2 * gap:.2f}" '
                f'rx="{rx:.2f}" fill="{fill}"/>'
            )
    icon_markup = ""
    if icon_rel and icon_size > 0:
        cx = code_size / 2
        half = icon_size / 2 + module * 0.9
        icon_markup = (
            f'<rect x="{cx - half:.1f}" y="{cx - half:.1f}" width="{half * 2:.1f}" '
            f'height="{half * 2:.1f}" rx="{module * 1.6:.1f}" fill="#FFFFFF"/>'
            f'<image href="{asset_uri(icon_rel, design_dir)}" x="{cx - icon_size / 2:.1f}" '
            f'y="{cx - icon_size / 2:.1f}" width="{icon_size}" height="{icon_size}"/>'
        )
    return (
        f'<svg width="{code_size}" height="{code_size}" viewBox="0 0 {code_size} {code_size}" '
        f'xmlns="http://www.w3.org/2000/svg">{"".join(rects)}{icon_markup}</svg>'
    )


def _in_finder(x: int, y: int, count: int) -> bool:
    size = 7
    zones = [(0, 0), (count - size, 0), (0, count - size)]
    return any(zx - 1 <= x < zx + size + 1 and zy - 1 <= y < zy + size + 1 for zx, zy in zones)


def decode_qr_from_image(image: Image.Image) -> str | None:
    """Decode the first QR barcode in an image (verification helper)."""
    import zxingcpp

    results = zxingcpp.read_barcodes(image)
    for result in results:
        if result.format == zxingcpp.BarcodeFormat.QRCode:
            return str(result.text)
    return None
