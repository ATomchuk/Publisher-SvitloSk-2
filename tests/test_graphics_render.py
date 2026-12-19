"""Graphics renderer tests: covers, GPV gates, determinism (TZ 4.4).

Traceability: INV-GRAPH-001, INV-GRAPH-002, REQ-GRAPH-001, REQ-GRAPH-002, REQ-TEL-010,
REQ-TEL-014
"""

import json
import shutil
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from publisher.graphics.cover import render_cover
from publisher.graphics.design import GraphicsRefused
from publisher.graphics.gpv import check_renderable, derive_intervals, render_gpv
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
