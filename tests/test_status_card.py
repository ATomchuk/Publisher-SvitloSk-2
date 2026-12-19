"""Status card renderer tests (phase 1 step 3, design_version 1.2 goldens).

Traceability: REQ-TEL-015
"""

import hashlib
import io
import json
from datetime import datetime
from pathlib import Path

import zxingcpp
from PIL import Image

from publisher.graphics.design import load_design
from publisher.graphics.status_card import QR_URL, render_status_card, save_status_card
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


def test_design_spec_renders_goldens_byte_for_byte() -> None:
    repo = Path(__file__).resolve().parents[1]
    params = json.loads(
        (repo / "design" / "golden" / "fixtures" / "render-params.json").read_text(encoding="utf-8")
    )
    current_version = load_design(repo / "design").get("design_version")
    for name, meta in params.items():
        if not name.startswith("status-"):
            continue
        if meta.get("design_version") not in (None, current_version):
            continue  # golden rendered at an older design version
        created = datetime.strptime(meta["created_at_local"], "%d.%m.%Y, %H:%M").replace(
            tzinfo=KYIV
        )
        image = render_status_card(
            state_label=meta["state_label"],
            restrictions=tuple(meta["restrictions"]),
            created_at=created,
        )
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        assert hashlib.sha256(buffer.getvalue()).hexdigest() == meta["expected_sha256"], name


def test_qr_with_center_icon_decodes_to_url() -> None:
    image = render_status_card(state_label="активний", restrictions=(), created_at=CREATED)
    results = zxingcpp.read_barcodes(image)
    assert [result.text for result in results] == [QR_URL]
