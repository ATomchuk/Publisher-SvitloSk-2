"""Message catalog and catalog-linter tests (ADR-0007).

Traceability: REQ-DOC-003, REQ-DOC-004
"""

import ast
import importlib.util
import string
from pathlib import Path

import pytest

from publisher import messages

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TERM_LINT_PATH = ROOT / "tools" / "term_lint.py"
_spec = importlib.util.spec_from_file_location("term_lint", TERM_LINT_PATH)
assert _spec is not None and _spec.loader is not None
term_lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(term_lint)


def _catalog_keys_in_code() -> tuple[set[str], set[str]]:
    """Literal keys passed to msg()/msg_list() anywhere under src/."""
    single: set[str] = set()
    lists: set[str] = set()
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Name) or func.id not in {"msg", "msg_list"}:
                continue
            if not node.args:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                (lists if func.id == "msg_list" else single).add(first.value)
    return single, lists


def test_every_catalog_key_used_in_code_exists() -> None:
    catalog = messages.load_catalog("uk")
    single, lists = _catalog_keys_in_code()
    assert single, "no msg() keys found in src/"
    missing = sorted(key for key in single | lists if key not in catalog)
    assert missing == [], f"missing catalog keys: {missing}"
    for key in lists:
        assert isinstance(catalog[key], list), f"{key} must be a list"


def test_catalog_values_have_balanced_placeholders() -> None:
    formatter = string.Formatter()
    catalog = messages.load_catalog("uk")
    for key, value in catalog.items():
        if not isinstance(value, str):
            continue
        try:
            fields = list(formatter.parse(value))
        except ValueError as exc:
            pytest.fail(f"{key}: broken format template ({exc})")
        for _literal, field_name, _spec, _conversion in fields:
            assert field_name is None or isinstance(field_name, str)


def test_msg_formats_and_rejects_missing_parts() -> None:
    assert messages.msg("telegram.cover.today", date="11.12.2026") == (
        "Журнал знеструмлень на 11.12.2026."
    )
    with pytest.raises(messages.MessageError, match="missing"):
        messages.msg("telegram.no.such.key")
    with pytest.raises(messages.MessageError, match="unfilled"):
        messages.msg("telegram.cover.today")


def test_unknown_language_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(messages.MessageError, match="missing"):
        messages.load_catalog("xx")
    assert "uk" in messages.available_languages()


def test_language_switch_uses_second_catalog(tmp_path: Path, monkeypatch) -> None:
    catalog = {
        "schema_version": 1,
        "lang": "en",
        "telegram": {"cover": {"today": "Outage journal for {date}."}},
    }
    import json

    (tmp_path / "en.yml").write_text(json.dumps(catalog), encoding="utf-8")
    monkeypatch.setattr(messages, "MESSAGES_DIR", tmp_path)
    messages.reset_cache()
    assert messages.msg("telegram.cover.today", lang="en", date="x") == "Outage journal for x."
    messages.reset_cache()


def test_src_has_no_cyrillic_literals_outside_the_catalog() -> None:
    assert term_lint.check_cyrillic_literals(ROOT) == []


def test_catalog_linter_detects_violations(tmp_path: Path) -> None:
    bad_dir = tmp_path / "src" / "publisher"
    bad_dir.mkdir(parents=True)
    (bad_dir / "bad.py").write_text('TEXT = "Привіт"\n', encoding="utf-8")
    (bad_dir / "graphics").mkdir()
    (bad_dir / "graphics" / "svg.py").write_text('TEXT = "Привіт"\n', encoding="utf-8")
    problems = term_lint.check_cyrillic_literals(tmp_path)
    assert len(problems) == 1
    assert "bad.py:1" in problems[0]
