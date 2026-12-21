"""Status card renderer tests (design_version 1.8 goldens).

Traceability: REQ-TEL-015, REQ-GRAPH-003
"""

import json
from datetime import datetime
from pathlib import Path

import zxingcpp
from PIL import Image, ImageChops, ImageStat

from publisher.graphics.design import load_design
from publisher.graphics.status_card import (
    QR_URL,
    StatusCardSpec,
    render_status_card,
    save_status_card,
)
from publisher.timectx import KYIV

CREATED = datetime(2026, 12, 12, 15, 0, tzinfo=KYIV)


def test_status_card_size_mode_and_determinism(tmp_path: Path) -> None:
    first = render_status_card(state_label="активний", restrictions=(), created_at=CREATED)
    second = render_status_card(state_label="активний", restrictions=(), created_at=CREATED)
    assert first.size == (1280, 560) and first.mode == "RGB"
    assert first.tobytes() == second.tobytes()

    other = render_status_card(
        state_label="тимчасово недоступні",
        restrictions=("ГПВ-графік тимчасово не оновлюється",),
        created_at=CREATED,
    )
    assert other.tobytes() != first.tobytes()

    saved = save_status_card(
        tmp_path / "status.png",
        state_label="дані уточнюються",
        restrictions=("а", "б", "в", "г"),
        created_at=CREATED,
    )
    with Image.open(saved) as opened:
        assert opened.size == (1280, 560) and opened.mode == "RGB"


def _golden_diff(image: Image.Image, golden_path: Path) -> tuple[float, float]:
    """(mean abs diff, strong-diff share) vs the golden; size/mode must match."""
    with Image.open(golden_path) as golden:
        assert image.size == golden.size
        assert image.mode == golden.mode == "RGB"
        diff = ImageChops.difference(image, golden.convert("RGB"))
        mean_abs = sum(ImageStat.Stat(diff).mean) / 3
        strong = diff.convert("L").point(lambda v: 255 if v > 8 else 0).histogram()[255]
        return mean_abs, strong / (image.width * image.height)


def test_status_card_goldens_match_render() -> None:
    repo = Path(__file__).resolve().parents[1]
    params = json.loads(
        (repo / "design" / "golden" / "fixtures" / "render-params.json").read_text(encoding="utf-8")
    )
    current_version = load_design(repo / "design").get("design_version")
    covered = 0
    violations: list[str] = []
    for name, meta in params.items():
        if not name.startswith("status-") or not isinstance(meta, dict):
            continue
        if meta.get("design_version") != current_version:
            continue
        created = datetime.strptime(meta["created_at_local"], "%d.%m.%Y, %H:%M").replace(
            tzinfo=KYIV
        )
        image = render_status_card(
            state_label=meta["state_label"],
            restrictions=tuple(meta["restrictions"]),
            created_at=created,
        )
        covered += 1
        mean_abs, share = _golden_diff(image, repo / "design" / "golden" / name)
        # Cross-platform FreeType hinting tolerance (matches Facebook/Telegram goldens).
        if mean_abs > 5.0 or share > 0.10:
            violations.append(f"{name}: mean={mean_abs:.4f} share={share:.4%}")
    assert covered == 3
    assert not violations, "status golden diffs beyond tolerance: " + "; ".join(violations)


def test_status_card_spec_loads_colors_and_url_from_design(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    data = json.loads((repo / "design" / "design.json").read_text(encoding="utf-8"))
    data["qr"]["url"] = "https://example.invalid/svitlosk/"
    data["palette"]["canvas"] = "#112233"
    custom = tmp_path / "design.json"
    custom.write_text(json.dumps(data), encoding="utf-8")
    spec = StatusCardSpec.from_design(custom)
    assert spec.qr_url == "https://example.invalid/svitlosk/"
    assert spec.canvas_bg == (0x11, 0x22, 0x33)


def test_qr_with_center_icon_decodes_to_url() -> None:
    image = render_status_card(state_label="активний", restrictions=(), created_at=CREATED)
    results = zxingcpp.read_barcodes(image)
    assert [result.text for result in results] == [QR_URL]
