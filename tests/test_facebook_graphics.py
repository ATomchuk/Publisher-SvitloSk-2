"""Facebook graphics tests (TZ section 4.3; design 1.8 candidate).

Traceability: INV-GRAPH-001, REQ-FB-003, REQ-GRAPH-002, REQ-GRAPH-003
"""

import io
import json
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat

from publisher.graphics.design import GraphicsRefused, decode_qr_from_image, load_design
from publisher.graphics.facebook_carousel import (
    build_carousel_htmls,
    render_facebook_carousel,
)
from publisher.graphics.facebook_cover import build_facebook_cover_html, render_facebook_cover
from publisher.model import parse_gpv_slice
from publisher.source import FixtureFetcher, SourceClient
from publisher.timectx import KYIV, RunContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CTX = RunContext.fix(now=datetime(2026, 12, 11, 9, 0, tzinfo=KYIV))
CREATED = datetime(2026, 12, 11, 9, 0, tzinfo=KYIV)


def _fixture_model(key: str):
    fetcher = FixtureFetcher(FIXTURES)
    snapshot = SourceClient(fetcher, fetcher).collect(CTX)
    return parse_gpv_slice(key, snapshot.datasets[key].payload)


def _png_bytes(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_facebook_cover_size_mode_and_determinism() -> None:
    for variant, target in (("today", date(2026, 12, 11)), ("tomorrow", date(2026, 12, 12))):
        first = render_facebook_cover(variant, target)
        second = render_facebook_cover(variant, target)
        assert first.size == (1200, 630)
        assert first.mode == "RGB"
        assert _png_bytes(first) == _png_bytes(second)


def test_facebook_cover_uses_carousel_bulb_motif() -> None:
    design = load_design()
    assert "bulb_motif" in design["facebook_cover"]
    assert "background" not in design["facebook_cover"]
    for variant, target in (("today", date(2026, 12, 11)), ("tomorrow", date(2026, 12, 12))):
        html_doc = build_facebook_cover_html(design, variant, target)
        assert 'id="bulbToday"' in html_doc
        assert 'stroke-opacity=".82"' in html_doc  # PCB traces of the carousel motif


def test_carousel_renders_four_cards_deterministically() -> None:
    model = _fixture_model("gpv/today")
    first = render_facebook_carousel(model, created_at=CREATED)
    second = render_facebook_carousel(model, created_at=CREATED)
    assert len(first) == 4
    for card in first:
        assert card.size == (1440, 1440)
        assert card.mode == "RGB"
    assert [_png_bytes(c) for c in first] == [_png_bytes(c) for c in second]


def test_carousel_tomorrow_variant_renders() -> None:
    today = _fixture_model("gpv/today")
    tomorrow = replace(today, key="gpv/tomorrow", date="2026-12-12")
    cards = render_facebook_carousel(tomorrow, created_at=CREATED)
    assert len(cards) == 4
    assert all(card.size == (1440, 1440) for card in cards)


def test_carousel_cover_qr_decodes() -> None:
    model = _fixture_model("gpv/today")
    cards = render_facebook_carousel(model, created_at=CREATED)
    design = load_design()
    assert decode_qr_from_image(cards[0]) == design["qr"]["url"]


def test_carousel_gates_refuse_waiting_and_unparsed() -> None:
    model = _fixture_model("gpv/today")
    with pytest.raises(GraphicsRefused):
        render_facebook_carousel(replace(model, status="waiting"), created_at=CREATED)
    with pytest.raises(GraphicsRefused):
        render_facebook_carousel(replace(model, unparsed_notice="broken"), created_at=CREATED)


def test_carousel_html_normative_texts() -> None:
    model = _fixture_model("gpv/today")
    design = load_design()
    docs = build_carousel_htmls(model, created_at=CREATED, design=design)
    joined = "\n".join(docs)
    assert "Світло відсутнє" in joined
    assert "Світла немає" not in joined
    assert "11 грудня 2026" in docs[0]
    assert "року" not in docs[0]
    # Date badges unified with the cover: uppercase weekday, measured segments.
    assert "П’ЯТНИЦЯ" in docs[0]
    assert "П’ЯТНИЦЯ" in docs[1]
    assert "11.12.2026" in docs[1]
    # Queue pill in the top-right corner stays legible at phone widths.
    assert design["facebook_carousel"]["page"]["group_pill"]["font"] >= 24
    # Queue groups per page, in order, without repetition across pages.
    assert "1.1, 1.2, 2.1, 2.2" in docs[1]
    assert "3.1, 3.2, 4.1, 4.2" in docs[2]
    assert "5.1, 5.2, 6.1, 6.2" in docs[3]
    assert "2/4" in docs[1] and "4/4" in docs[3]


def _golden_diff(image, golden_path: Path) -> tuple[float, float]:
    """(mean abs diff, strong-diff share) vs the golden; size/mode must match."""
    with Image.open(golden_path) as golden:
        assert image.size == golden.size
        assert image.mode == golden.mode == "RGB"
        diff = ImageChops.difference(image, golden.convert("RGB"))
        mean_abs = sum(ImageStat.Stat(diff).mean) / 3
        strong = diff.convert("L").point(lambda v: 255 if v > 8 else 0).histogram()[255]
        return mean_abs, strong / (image.width * image.height)


def test_facebook_goldens_match_render() -> None:
    repo = Path(__file__).resolve().parents[1]
    params = json.loads(
        (repo / "design" / "golden" / "fixtures" / "render-params.json").read_text(encoding="utf-8")
    )
    current_version = load_design(repo / "design").get("design_version")
    today_model = _fixture_model("gpv/today")
    carousel_cache: dict[str, list] = {}
    covered = 0
    violations: list[str] = []
    for name, meta in params.items():
        if not isinstance(meta, dict) or meta.get("design_version") != current_version:
            continue
        renderer = meta.get("renderer")
        if renderer == "publisher.graphics.facebook_cover":
            image = render_facebook_cover(
                str(meta["variant"]), date.fromisoformat(str(meta["date"]))
            )
        elif renderer == "publisher.graphics.facebook_carousel":
            variant = str(meta["variant"])
            if variant not in carousel_cache:
                model = (
                    today_model
                    if variant == "today"
                    else replace(today_model, key="gpv/tomorrow", date=str(meta["date"]))
                )
                carousel_cache[variant] = render_facebook_carousel(model, created_at=CREATED)
            image = carousel_cache[variant][int(meta["card"])]
        else:
            continue
        covered += 1
        mean_abs, share = _golden_diff(image, repo / "design" / "golden" / name)
        if mean_abs > 5.0 or share > 0.10:
            violations.append(f"{name}: mean={mean_abs:.2f} share={share:.2%}")
    assert covered == 10  # 2 covers + 2 carousels of 4 cards
    assert not violations, "golden diffs beyond tolerance: " + "; ".join(violations)
