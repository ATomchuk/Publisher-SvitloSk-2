"""Graphics renderer tests: covers, GPV gates, determinism (TZ 4.4).

Traceability: INV-GRAPH-001, INV-GRAPH-002, REQ-GRAPH-001, REQ-GRAPH-002, REQ-GRAPH-003,
REQ-TEL-010, REQ-TEL-014
"""

import copy
import json
import shutil
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat

from publisher.graphics.cover import build_cover_html, render_cover
from publisher.graphics.design import GraphicsRefused, load_design
from publisher.graphics.gpv import build_gpv_html, check_renderable, derive_intervals, render_gpv
from publisher.model import SubQueue, parse_gpv_slice
from publisher.timectx import KYIV

REPO = Path(__file__).resolve().parents[1]
CREATED = datetime(2026, 12, 4, 7, 0, tzinfo=KYIV)


def _golden_gpv():
    payload = json.loads(
        (REPO / "design/golden/fixtures/gpv-today.json").read_text(encoding="utf-8")
    )
    return parse_gpv_slice("gpv/today", payload)


def test_cover_render_deterministic_and_sized() -> None:
    first = render_cover("today", date(2026, 12, 6))
    second = render_cover("today", date(2026, 12, 6))
    assert first.size == (1280, 560) and first.mode == "RGB"
    assert first.tobytes() == second.tobytes()
    tomorrow = render_cover("tomorrow", date(2026, 12, 7))
    assert tomorrow.size == (1280, 560)
    assert tomorrow.tobytes() != first.tobytes()


def test_gpv_render_deterministic_and_sized() -> None:
    model = _golden_gpv()
    image = render_gpv(model, created_at=CREATED)
    assert image.size == (1280, 2308) and image.mode == "RGB"
    again = render_gpv(model, created_at=CREATED)
    assert again.tobytes() == image.tobytes()


def test_gpv_tomorrow_variant_deterministic_and_differs() -> None:
    model = _golden_gpv()
    today = render_gpv(model, created_at=CREATED)
    tomorrow = render_gpv(model, created_at=CREATED, variant="tomorrow")
    assert tomorrow.size == (1280, 2308) and tomorrow.mode == "RGB"
    assert tomorrow.tobytes() != today.tobytes()
    again = render_gpv(model, created_at=CREATED, variant="tomorrow")
    assert again.tobytes() == tomorrow.tobytes()


def test_gpv_gates_refuse_bad_inputs() -> None:
    model = _golden_gpv()
    waiting_payload = json.loads(
        (REPO / "fixtures/synthetic-gpv-waiting.json").read_text(encoding="utf-8")
    )
    with pytest.raises(GraphicsRefused, match="waiting"):
        check_renderable(parse_gpv_slice("gpv/today", waiting_payload))

    unparsed_payload = json.loads(
        (REPO / "fixtures/synthetic-gpv-unparsed-notice.json").read_text(encoding="utf-8")
    )
    with pytest.raises(GraphicsRefused, match="unparsed_notice"):
        check_renderable(parse_gpv_slice("gpv/today", unparsed_payload))

    mismatched = replace(model.subqueues["1.1"], intervals=())
    bad_model = replace(model, subqueues={**model.subqueues, "1.1": mismatched})
    with pytest.raises(GraphicsRefused, match="do not match"):
        check_renderable(bad_model)

    grid = list("1" * 48)
    for slot in (0, 4, 8, 12, 16, 20, 24):
        grid[slot] = "0"
    grid_text = "".join(grid)
    seven = SubQueue("1.1", grid_text, derive_intervals(grid_text))
    assert len(seven.intervals) == 7
    bad_model = replace(model, subqueues={**model.subqueues, "1.1": seven})
    with pytest.raises(GraphicsRefused, match="more than 6"):
        check_renderable(bad_model)

    expired_model = replace(model, status="expired")
    with pytest.raises(GraphicsRefused, match="expired"):
        check_renderable(expired_model)


def test_design_manifest_tamper_refuses_render(tmp_path: Path) -> None:
    copied = tmp_path / "design"
    shutil.copytree(REPO / "design", copied)
    asset = copied / "assets" / "icon-dark.png"
    asset.write_bytes(asset.read_bytes() + b"x")
    with pytest.raises(GraphicsRefused, match="hash mismatch"):
        render_cover("today", date(2026, 12, 6), design_dir=copied)


def test_cover_reads_background_3d_colors_from_design_json() -> None:
    design = copy.deepcopy(load_design(REPO / "design"))
    design["covers"]["background_3d"]["capsule_colors"]["today"]["O"] = "#123456"
    design["covers"]["background_3d"]["bulb_gradient"]["today"] = ["#111111", "#222222"]
    html_doc = build_cover_html(design, "today", date(2026, 12, 6), REPO / "design")
    assert "#123456" in html_doc
    assert "#111111" in html_doc
    assert "#222222" in html_doc


def _grid_with_periods(count: int) -> str:
    slots = ["1"] * 48
    for idx in range(count):
        start = idx * 8
        slots[start] = "0"
        slots[start + 1] = "0"
    return "".join(slots)


def _five_six_period_gpv():
    model = _golden_gpv()
    five_grid = _grid_with_periods(5)
    six_grid = _grid_with_periods(6)
    zero_grid = "1" * 48
    return replace(
        model,
        subqueues={
            **model.subqueues,
            "1.1": SubQueue("1.1", five_grid, derive_intervals(five_grid)),
            "1.2": SubQueue("1.2", six_grid, derive_intervals(six_grid)),
            "2.1": SubQueue("2.1", zero_grid, ()),
        },
    )


def test_gpv_adaptive_table_five_and_six_periods_layout() -> None:
    design = load_design(REPO / "design")
    stack = design["gpv"]["interval_stack"]
    avail = float(stack["available_height"])
    for entry in stack["base"]:
        periods = int(entry["periods"])
        plates_h = periods * float(entry["height"]) + max(0, periods - 1) * float(entry["gap"])
        assert plates_h <= avail, f"periods={periods} exceeds available_height"

    model = _five_six_period_gpv()
    assert len(model.subqueues["1.1"].intervals) == 5
    assert len(model.subqueues["1.2"].intervals) == 6
    check_renderable(model)
    html_doc = build_gpv_html(model, created_at=CREATED, design=design, design_dir=REPO / "design")
    assert "height:40.0px" in html_doc
    assert "margin-top:7.0px" in html_doc
    assert "font-size:23px" in html_doc
    assert "height:35.0px" in html_doc
    assert "margin-top:5.0px" in html_doc
    assert "font-size:21px" in html_doc
    assert "20:00–21:00" in html_doc


def test_gpv_render_five_and_six_periods_deterministic() -> None:
    base = render_gpv(_golden_gpv(), created_at=CREATED)
    model = _five_six_period_gpv()
    first = render_gpv(model, created_at=CREATED)
    second = render_gpv(model, created_at=CREATED)
    assert first.size == (1280, 2308) and first.mode == "RGB"
    assert first.tobytes() == second.tobytes()
    assert first.tobytes() != base.tobytes()


def _golden_diff(image: Image.Image, golden_path: Path) -> tuple[float, float]:
    """(mean abs diff, strong-diff share) vs the golden; size/mode must match."""
    with Image.open(golden_path) as golden:
        assert image.size == golden.size
        assert image.mode == golden.mode == "RGB"
        diff = ImageChops.difference(image, golden.convert("RGB"))
        mean_abs = sum(ImageStat.Stat(diff).mean) / 3
        strong = diff.convert("L").point(lambda v: 255 if v > 8 else 0).histogram()[255]
        return mean_abs, strong / (image.width * image.height)


def test_telegram_goldens_match_render() -> None:
    params = json.loads(
        (REPO / "design" / "golden" / "fixtures" / "render-params.json").read_text(encoding="utf-8")
    )
    current_version = load_design(REPO / "design").get("design_version")
    covered = 0
    violations: list[str] = []
    for name, meta in params.items():
        if not isinstance(meta, dict) or meta.get("design_version") != current_version:
            continue
        if name.startswith("cover-") and not name.startswith("cover-facebook-"):
            image = render_cover(
                str(meta["variant"]),
                date.fromisoformat(str(meta["date"])),
            )
        elif name.startswith("gpv-"):
            payload = json.loads(
                (REPO / "design" / "golden" / str(meta["input"])).read_text(encoding="utf-8")
            )
            model = parse_gpv_slice("gpv/today", payload)
            created = datetime.strptime(str(meta["created_at_local"]), "%d.%m.%Y, %H:%M").replace(
                tzinfo=KYIV
            )
            image = render_gpv(
                model,
                created_at=created,
                variant=str(meta.get("variant", "today")),
            )
        else:
            continue
        covered += 1
        mean_abs, share = _golden_diff(image, REPO / "design" / "golden" / name)
        if mean_abs > 5.0 or share > 0.10:
            violations.append(f"{name}: mean={mean_abs:.2f} share={share:.2%}")
    assert covered == 4  # 2 covers + 2 GPVs
    assert not violations, "telegram golden diffs beyond tolerance: " + "; ".join(violations)
