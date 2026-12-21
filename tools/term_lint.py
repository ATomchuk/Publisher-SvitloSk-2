"""Lint terminology registry consistency against publisher schemas and docs.

Default mode is offline: registry vs its schema, local enum sync with the
four package schemas, code_refs/data_paths existence, deprecated-token scan.
``--check-upstream`` additionally compares shared:parser terms and their
enum sets with Parser-SvitloSk-2 over the network.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import sys
import tokenize
import urllib.request
from pathlib import Path
from typing import Any

try:
    import yaml
    from jsonschema import Draft202012Validator, FormatChecker
except ImportError as exc:  # pragma: no cover - exercised by missing dev deps
    print(
        f"ERROR: missing dev dependency ({exc}). "
        "Install project dev dependencies (pyyaml, jsonschema) into .venv first.",
        file=sys.stderr,
    )
    raise SystemExit(2) from exc

ROOT = Path(__file__).resolve().parent.parent
#: Product UI strings must live in messages/*.yml (ADR-0007). Graphics modules
#: draw design-bound SVG text and are exempt until image variants are approved.
CYRILLIC_LITERAL_EXEMPT = ("src/publisher/graphics/",)
CYRILLIC = set("абвгґдеєжзиіїйклмнопрстуфхцчшщьюяАБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЬЮЯ")
ALLOW_MARKER = "# i18n:"


def _docstring_ranges(tree: ast.AST) -> list[tuple[int, int]]:
    """Line ranges of module/class/function docstrings (exempt from the rule)."""
    ranges: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", [])
        if not body or not isinstance(body[0], ast.Expr):
            continue
        value = body[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            ranges.append((value.lineno, value.end_lineno or value.lineno))
    return ranges


def check_cyrillic_literals(root: Path) -> list[str]:
    """Find Cyrillic UI literals in src outside the message catalog."""
    errors: list[str] = []
    fstring_middle = getattr(tokenize, "FSTRING_MIDDLE", -1)
    for path in sorted((root / "src").rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(CYRILLIC_LITERAL_EXEMPT):
            continue
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        try:
            tree = ast.parse(text)
        except SyntaxError:
            errors.append(f"{relative}: не вдалося розібрати файл")
            continue
        docstrings = _docstring_ranges(tree)
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type not in (tokenize.STRING, fstring_middle):
                continue
            if not any(char in CYRILLIC for char in token.string):
                continue
            line = token.start[0]
            if any(start <= line <= end for start, end in docstrings):
                continue
            if ALLOW_MARKER in lines[line - 1]:
                continue
            snippet = token.string.replace("\n", "\\n")[:60]
            errors.append(
                f"{relative}:{line}: кириличний літерал поза каталогом повідомлень: {snippet!r}"
            )
    return errors


PARSER_RAW = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/main/"

SKIP_DOC_NAMES = {"terminology.md", "CHANGELOG.md"}

# (enum id, schema file, JSON pointer into the schema document)
LOCAL_ENUM_CHECKS: list[tuple[str, str, list[str]]] = [
    (
        "enum.output.channel",
        "schemas/STATE_v2.schema.json",
        ["$defs", "material", "properties", "channel", "enum"],
    ),
    (
        "enum.material.role",
        "schemas/STATE_v2.schema.json",
        ["$defs", "material", "properties", "role", "enum"],
    ),
    (
        "enum.material.state",
        "schemas/STATE_v2.schema.json",
        ["$defs", "material", "properties", "op_state", "enum"],
    ),
    ("enum.run.mode", "schemas/RUN_REPORT_v1.schema.json", ["properties", "mode", "enum"]),
    ("enum.run.result", "schemas/RUN_REPORT_v1.schema.json", ["properties", "result", "enum"]),
    (
        "enum.feed.status",
        "schemas/DATA_FEED_DAILY_v1.schema.json",
        ["properties", "status", "enum"],
    ),
    (
        "enum.feed.today_status",
        "schemas/DATA_FEED_DAILY_v1.schema.json",
        ["$defs", "today", "properties", "status", "enum"],
    ),
    (
        "enum.feed.tomorrow_status",
        "schemas/DATA_FEED_DAILY_v1.schema.json",
        ["$defs", "tomorrow", "properties", "status", "enum"],
    ),
    (
        "enum.settlement.unit_type",
        "schemas/DATA_FEED_DAILY_v1.schema.json",
        ["$defs", "locality", "properties", "type", "enum"],
    ),
    (
        "enum.event.kind",
        "schemas/DATA_FEED_DAILY_v1.schema.json",
        ["$defs", "event", "properties", "type", "enum"],
    ),
    (
        "enum.event.state",
        "schemas/DATA_FEED_DAILY_v1.schema.json",
        ["$defs", "event", "properties", "state", "enum"],
    ),
    (
        "enum.feed.time_status",
        "schemas/DATA_FEED_DAILY_v1.schema.json",
        ["$defs", "event", "properties", "time_status", "enum"],
    ),
]

# (enum id, parser schema path, JSON pointer) — checked only with --check-upstream.
UPSTREAM_ENUM_CHECKS: list[tuple[str, str, list[str]]] = [
    ("enum.slice.status", "schemas/address-slice.schema.json", ["$defs", "sliceStatus", "enum"]),
    (
        "enum.address_status",
        "schemas/address-slice.schema.json",
        ["$defs", "addressStatus", "enum"],
    ),
    ("enum.change_type", "schemas/address-slice.schema.json", ["$defs", "changeType", "enum"]),
    ("enum.gpv.status", "schemas/gpv-slice.schema.json", ["properties", "status", "enum"]),
    ("enum.contour.status", "schemas/status.schema.json", ["properties", "status", "enum"]),
    ("enum.source_state", "schemas/status.schema.json", ["properties", "source_state", "enum"]),
]

# Enum ids whose values are legitimate literals for mode/result/status/state
# assignments in future src/ code.
SRC_LITERAL_ENUM_IDS = [
    "enum.run.mode",
    "enum.run.result",
    "enum.material.state",
    "enum.material.role",
    "enum.output.channel",
    "enum.feed.status",
    "enum.feed.today_status",
    "enum.feed.tomorrow_status",
    "enum.feed.time_status",
    "enum.event.state",
    "enum.slice.status",
    "enum.gpv.status",
    "enum.contour.status",
]


def load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def nested(obj: Any, pointer: list[str]) -> Any:
    cur = obj
    for key in pointer:
        cur = cur[key]
    return cur


def fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "publisher-term-lint"})
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed GitHub raw URLs
        return str(resp.read().decode("utf-8"))


def enum_values(term: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [(str(v["value"]), str(v["uk"]), str(v["en"])) for v in term.get("values") or []]


def main() -> int:
    parser = argparse.ArgumentParser(description="Lint terminology registry consistency")
    parser.add_argument(
        "--check-upstream",
        action="store_true",
        help="Also compare shared:parser terms with Parser-SvitloSk-2 (network)",
    )
    args = parser.parse_args()

    errors: list[str] = []

    terms_data = yaml.safe_load((ROOT / "terminology" / "terms.yaml").read_text(encoding="utf-8"))
    terms_schema = load_json(ROOT / "terminology" / "terms.schema.json")
    try:
        Draft202012Validator(terms_schema, format_checker=FormatChecker()).validate(terms_data)
    except Exception as exc:  # jsonschema ValidationError and friends
        errors.append(f"terms.yaml does not match terms.schema.json: {exc}")
        terms_data = {"terms": []}

    terms: list[dict[str, Any]] = terms_data.get("terms") or []
    seen_ids: set[str] = set()
    by_id: dict[str, dict[str, Any]] = {}
    for term in terms:
        tid = str(term.get("id"))
        if tid in seen_ids:
            errors.append(f"Duplicate term id: {tid}")
        seen_ids.add(tid)
        by_id[tid] = term

    deprecated_tokens: list[str] = []
    for term in terms:
        if term.get("status") == "deprecated":
            rep = term.get("replaced_by")
            if not rep or rep not in by_id:
                errors.append(
                    f"Deprecated term {term['id']} has missing/unknown replaced_by={rep!r}"
                )
            deprecated_tokens.append(str(term["id"]).split(".", 1)[-1])

    enum_map: dict[str, set[str]] = {
        str(t["id"]): {str(v["value"]) for v in t["values"]}
        for t in terms
        if t.get("kind") == "enum_set"
    }

    # Local enum sync with the four package schemas.
    schema_cache: dict[str, dict[str, Any]] = {}
    for enum_id, schema_name, pointer in LOCAL_ENUM_CHECKS:
        if schema_name not in schema_cache:
            schema_cache[schema_name] = load_json(ROOT / schema_name)
        try:
            schema_vals = {str(v) for v in nested(schema_cache[schema_name], pointer)}
        except (KeyError, TypeError) as exc:
            errors.append(
                f"{enum_id}: cannot read enum at {'/'.join(pointer)} in {schema_name}: {exc}"
            )
            continue
        if enum_id not in enum_map:
            errors.append(f"Missing {enum_id} in terminology/terms.yaml")
        elif enum_map[enum_id] != schema_vals:
            errors.append(
                f"Enum mismatch for {enum_id}: terms={sorted(enum_map[enum_id])} "
                f"vs {schema_name}={sorted(schema_vals)}"
            )

    # code_refs / data_paths existence (data_branch paths live outside this tree).
    for term in terms:
        if term.get("status") == "canonical":
            for code_ref in term.get("code_refs") or []:
                if not (ROOT / str(code_ref).rstrip("/")).exists():
                    errors.append(f"{term['id']}: code_ref missing: {code_ref}")
        if term.get("data_branch") is True:
            continue
        for data_path in term.get("data_paths") or []:
            if not (ROOT / str(data_path).rstrip("/")).exists():
                errors.append(f"{term['id']}: data_path missing: {data_path}")

    # Deprecated identifier tokens must not appear in active docs.
    if deprecated_tokens:
        doc_files = sorted(ROOT.glob("*.md"))
        docs_dir = ROOT / "docs"
        if docs_dir.is_dir():
            doc_files += sorted(docs_dir.glob("*.md"))
        for md_path in doc_files:
            if md_path.name in SKIP_DOC_NAMES:
                continue
            text = md_path.read_text(encoding="utf-8")
            for token in deprecated_tokens:
                if re.search(rf"\b{re.escape(token)}\b", text):
                    errors.append(
                        f"Deprecated identifier {token!r} used in {md_path.relative_to(ROOT)}"
                    )

    # Future src/: mode/result/status/state literals must belong to a known enum set.
    src_dir = ROOT / "src"
    src_checked = src_dir.is_dir()
    if src_checked:
        allowed: set[str] = set()
        for enum_id in SRC_LITERAL_ENUM_IDS:
            allowed |= enum_map.get(enum_id, set())
        literal_re = re.compile(
            r"\b(?:mode|result|status|state|op_state|channel|role)\s*(?:==|!=|=)\s*[\"']([a-z0-9][a-z0-9_-]*)[\"']"
        )
        for py_path in sorted(src_dir.rglob("*.py")):
            text = py_path.read_text(encoding="utf-8")
            for line_number, line in enumerate(text.splitlines(), 1):
                for match in literal_re.finditer(line):
                    value = match.group(1)
                    if value not in allowed:
                        errors.append(
                            f"Literal {value!r} is not in any known enum set "
                            f"({py_path.relative_to(ROOT)}:{line_number})"
                        )

    upstream_checked = 0
    if args.check_upstream:
        try:
            upstream_terms_data = yaml.safe_load(fetch_text(PARSER_RAW + "terminology/terms.yaml"))
        except Exception as exc:
            errors.append(f"upstream fetch failed for Parser terms.yaml: {exc}")
            upstream_terms_data = {"terms": []}
        upstream_by_id = {str(t.get("id")): t for t in upstream_terms_data.get("terms") or []}

        for term in terms:
            notes = str(term.get("notes") or "")
            if not notes.startswith("shared:parser"):
                continue
            upstream_checked += 1
            up = upstream_by_id.get(str(term["id"]))
            if up is None:
                errors.append(f"{term['id']}: shared term missing in Parser terms.yaml")
                continue
            for key in ("kind", "uk", "en"):
                if str(term.get(key)) != str(up.get(key)):
                    errors.append(
                        f"{term['id']}: {key} differs from Parser "
                        f"(publisher={term.get(key)!r}, parser={up.get(key)!r})"
                    )
            for key in ("aliases_uk", "aliases_en"):
                if list(term.get(key) or []) != list(up.get(key) or []):
                    errors.append(f"{term['id']}: {key} differs from Parser")
            if term.get("kind") == "enum_set" and enum_values(term) != enum_values(up):
                errors.append(f"{term['id']}: enum values (value/uk/en) differ from Parser")

        for enum_id, schema_path, pointer in UPSTREAM_ENUM_CHECKS:
            try:
                up_schema = json.loads(fetch_text(PARSER_RAW + schema_path))
                schema_vals = {str(v) for v in nested(up_schema, pointer) if v is not None}
            except Exception as exc:
                errors.append(
                    f"{enum_id}: upstream schema fetch/read failed ({schema_path}): {exc}"
                )
                continue
            if enum_id not in enum_map:
                errors.append(f"Missing {enum_id} in terminology/terms.yaml")
            elif enum_map[enum_id] != schema_vals:
                errors.append(
                    f"Upstream enum mismatch for {enum_id}: terms={sorted(enum_map[enum_id])} "
                    f"vs Parser {schema_path}={sorted(schema_vals)}"
                )

    # ADR-0007: user-visible product strings come from messages/*.yml only.
    errors.extend(check_cyrillic_literals(ROOT))

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    src_note = "src literals synced" if src_checked else "src literals skipped (no src/ yet)"
    upstream_note = (
        f"upstream shared terms synced ({upstream_checked})"
        if args.check_upstream
        else "upstream check skipped"
    )
    print(
        f"OK: term_lint passed ({len(terms)} unique terms, "
        f"{len(LOCAL_ENUM_CHECKS)}/{len(LOCAL_ENUM_CHECKS)} local enum sets synced, "
        f"{src_note}, {upstream_note}, 0 deprecated usages)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
