"""Status card renderer tests (phase 1 step 3, draft samples)."""

from datetime import datetime
from pathlib import Path

from PIL import Image

from publisher.graphics.status_card import render_status_card, save_status_card
from publisher.timectx import KYIV

CREATED = datetime(2026, 12, 12, 15, 0, tzinfo=KYIV)


def test_status_card_size_mode_and_determinism(tmp_path: Path) -> None:
    first = render_status_card(state_label="активний", restrictions=(), created_at=CREATED)
    second = render_status_card(state_label="активний", restrictions=(), created_at=CREATED)
    assert first.size == (1280, 360) and first.mode == "RGB"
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
        assert opened.size == (1280, 360) and opened.mode == "RGB"
