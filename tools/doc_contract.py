"""Documentation contract checker (ADR-0001).

Validates the documentation tree under ``docs/`` against its own machine
registries: links and anchors (Cyrillic file names included), requirement,
invariant and ADR identifiers, ADR format, status blocks, banned terminology
synonyms and the freshness of the generated reference pages.

Usage::

    uv run python tools/doc_contract.py            # check (default)
    uv run python tools/doc_contract.py --write    # regenerate 04-reference/generated/

Exit code 0 when there are no problems, 1 otherwise. Warnings never fail the
run; problems do.
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    print("doc_contract: PyYAML is required (run: uv sync --frozen)")
    raise SystemExit(2) from None

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
DATA = DOCS / "_data"
GENERATED = DOCS / "04-reference" / "generated"
TERMS = ROOT / "terminology" / "terms.yaml"
I18N_STATUS = DATA / "i18n-status.yml"
TRANSLATIONS = DOCS / "en"
MESSAGES_DIR = ROOT / "messages"

problems: list[str] = []
warnings: list[str] = []


def fail(message: str) -> None:
    problems.append(message)


def warn(message: str) -> None:
    warnings.append(message)


def ok(message: str) -> None:
    print(f"  ok   {message}")


def load_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        fail(f"{path.relative_to(ROOT).as_posix()}: не читається — {exc}")
        return {}


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


# ---------------------------------------------------------------- документи

LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
ID_ATTR_RE = re.compile(r"\{#([a-z0-9][a-z0-9-]*)\}")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
ADR_ID_RE = re.compile(r"\bADR-\d{4}\b")
REQ_ID_RE = re.compile(r"\bREQ-[A-Z]{2,5}-\d{3}\b")
INV_ID_RE = re.compile(r"\bINV-[A-Z]{2,5}-\d{3}\b")
TERM_RE = re.compile(r"\bterm\.[a-z0-9_]+\b")


def strip_code(text: str) -> str:
    """Drop fenced code blocks so sample links are not parsed."""
    return re.sub(r"```.*?```", "", text, flags=re.S)


def slugify(heading: str) -> str:
    text = heading.strip().lower()
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\*\*([^*]*)\*\*", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\{#[^}]*\}", "", text)
    out: list[str] = []
    for char in text:
        if char.isalnum() or char in "-_":
            out.append(char)
        elif char.isspace():
            out.append("-")
    return re.sub(r"-{2,}", "-", "".join(out)).strip("-")


class Page:
    """One documentation page with its links and anchors."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.raw = path.read_text(encoding="utf-8")
        self.text = strip_code(self.raw)
        self.anchors: set[str] = set(ID_ATTR_RE.findall(self.raw))
        for line in self.text.splitlines():
            match = HEADING_RE.match(line)
            if match:
                self.anchors.add(slugify(match.group(2)))
        self.links: list[tuple[str, int]] = []
        for line_no, line in enumerate(self.text.splitlines(), 1):
            for _label, target in LINK_RE.findall(line):
                self.links.append((target, line_no))


def resolve_exact_case(base: Path, relative: str) -> Path | None:
    """Resolve a link target requiring exact on-disk case on every component.

    Windows and macOS resolve paths case-insensitively, Linux does not; checking
    the real directory entries keeps local runs and CI in agreement.
    """
    current = base
    for part in PurePosixPath(relative.replace("\\", "/")).parts:
        if part in ("", "."):
            continue
        if part == "..":
            current = current.parent
            continue
        try:
            names = {entry.name for entry in current.iterdir()}
        except OSError:
            return None
        if part not in names:
            return None
        current = current / part
    return current


def doc_files() -> list[Path]:
    return sorted(path for path in DOCS.rglob("*.md") if path.is_file())


def check_links(pages: dict[Path, Page]) -> int:
    checked = 0
    for page in pages.values():
        for target, line_no in page.links:
            if target.startswith(("http://", "https://", "mailto:", "tel:")):
                continue
            path_part, _, fragment = target.partition("#")
            checked += 1
            if not path_part:
                target_path = page.path
            else:
                resolved = resolve_exact_case(page.path.parent, path_part)
                if resolved is None:
                    fail(
                        f"{rel(page.path)}:{line_no}: посилання в нікуди або хибний "
                        f"регістр -> {target}"
                    )
                    continue
                target_path = resolved
            if not fragment or target_path.suffix != ".md":
                continue
            anchor_page = pages.get(target_path) or Page(target_path)
            if fragment not in anchor_page.anchors:
                fail(
                    f"{rel(page.path)}:{line_no}: анкор не знайдено -> {target} "
                    f"(шукали «{fragment}»)"
                )
    return checked


def check_reachability(pages: dict[Path, Page]) -> None:
    start = (DOCS / "README.md").resolve()
    if start not in pages:
        fail("немає індексу docs/README.md")
        return
    seen: set[Path] = set()
    queue = [start]
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        page = pages.get(current)
        if page is None:
            continue
        for target, _line in page.links:
            path_part = target.split("#")[0]
            if not path_part.endswith(".md"):
                continue
            resolved = (current.parent / path_part).resolve()
            if resolved in pages and resolved not in seen:
                queue.append(resolved)
    for path in pages:
        if path not in seen:
            fail(f"{rel(path)}: сторінка не доступна з docs/README.md (сирітська)")


NORMATIVE_DIRS = ("01-product", "02-spec", "03-operations", "06-design")
STATUS_LINE_RE = re.compile(r"\*\*Статус:\*\*\s*`([a-z]+)`")


def check_status_blocks(pages: dict[Path, Page], statuses: set[str]) -> None:
    checked = 0
    for page in pages.values():
        parts = page.path.relative_to(DOCS).parts
        if len(parts) < 2 or parts[0] not in NORMATIVE_DIRS:
            continue
        checked += 1
        matches = STATUS_LINE_RE.findall(page.raw)
        if not matches:
            fail(f"{rel(page.path)}: немає блоку статусу «**Статус:** `...`»")
            continue
        for value in matches:
            if value not in statuses:
                fail(f"{rel(page.path)}: невідомий статус «{value}»")
    if checked and not any(
        "блок статусу" in item or "невідомий статус" in item for item in problems
    ):
        ok(f"статуси: {checked} нормативних сторінок мають валідний блок")


# ---------------------------------------------------------------- реєстри


def known_ids(data: dict[str, Any], key: str) -> set[str]:
    items = data.get(key)
    if not isinstance(items, list):
        return set()
    return {str(item["id"]) for item in items if isinstance(item, dict) and item.get("id")}


def check_requirements(
    data: dict[str, Any],
    naming: dict[str, Any],
    adr_ids: set[str],
    invariant_ids: set[str],
) -> set[str]:
    items = data.get("requirements")
    if not isinstance(items, list):
        fail("requirements.yml: відсутній список requirements")
        return set()
    statuses = set(naming.get("statuses", []))
    coverage_values = set(naming.get("coverage_statuses", []))
    domains = set(naming.get("domains", {}))
    pattern = re.compile(str(naming.get("id_patterns", {}).get("requirement", r"^REQ-")))
    ids: set[str] = set()
    for index, item in enumerate(items, 1):
        where = f"requirements.yml[{index}]"
        if not isinstance(item, dict):
            fail(f"{where}: запис не є обʼєктом")
            continue
        req_id = str(item.get("id", ""))
        if not pattern.match(req_id):
            fail(f"{where}: невалідний ID «{req_id}»")
        if req_id in ids:
            fail(f"{where}: повторений ID «{req_id}»")
        ids.add(req_id)
        domain = req_id.split("-")[1] if req_id.count("-") >= 2 else ""
        if domains and domain not in domains:
            fail(f"{where}: невідомий домен «{domain}» у {req_id}")
        title = item.get("title")
        if not isinstance(title, str) or len(title) < 10:
            fail(f"{where}: немає змістовного title")
        status = item.get("status")
        if status not in statuses:
            fail(f"{where}: невідомий статус «{status}»")
        coverage = item.get("coverage")
        if status == "implemented" and coverage not in coverage_values:
            fail(f"{where}: для implemented обовʼязкове coverage з {sorted(coverage_values)}")
        if coverage is not None and coverage not in coverage_values:
            fail(f"{where}: невідоме покриття «{coverage}»")
        tests = item.get("tests") or []
        if not isinstance(tests, list):
            fail(f"{where}: tests мусить бути списком")
            tests = []
        if coverage == "full" and not tests:
            fail(f"{where}: coverage: full вимагає хоча б одного тесту")
        test_exception = item.get("test_exception")
        if test_exception is not None and (
            not isinstance(test_exception, str) or len(test_exception.strip()) < 10
        ):
            fail(f"{where}: test_exception мусить бути змістовним поясненням")
        if status == "implemented" and not tests and not test_exception:
            fail(
                f"{where}: implemented без тестів — додай tests або test_exception із причиною"
            )
        if status == "implemented" and coverage == "missing" and not test_exception:
            fail(
                f"{where}: implemented із coverage: missing — потрібні tests або test_exception"
            )
        for test in tests:
            spec = str(test)
            file_part = spec.split("::")[0]
            target = ROOT / file_part
            if not target.exists():
                fail(f"{where}: файл тестів не знайдено -> {file_part}")
                continue
            if "::" in spec:
                func = spec.split("::", 1)[1]
                if f"def {func}(" not in target.read_text(encoding="utf-8"):
                    fail(f"{where}: функція тесту не знайдена -> {spec}")
        spec_page = item.get("spec")
        if spec_page:
            spec_path = (DOCS / str(spec_page).split("#")[0]).resolve()
            if not spec_path.exists():
                fail(f"{where}: сторінка специфікації не знайдена -> {spec_page}")
        for adr in item.get("adr") or []:
            if str(adr) not in adr_ids:
                fail(f"{where}: невідомий ADR -> {adr}")
        for inv in item.get("invariants") or []:
            if str(inv) not in invariant_ids:
                fail(f"{where}: невідомий інваріант -> {inv}")
    ok(f"вимоги: {len(ids)} записів, ID і статуси валідні")
    return ids


def check_invariants(
    data: dict[str, Any],
    naming: dict[str, Any],
    adr_ids: set[str],
    req_ids: set[str],
) -> set[str]:
    items = data.get("invariants")
    if not isinstance(items, list):
        fail("invariants.yml: відсутній список invariants")
        return set()
    domains = set(naming.get("domains", {}))
    pattern = re.compile(str(naming.get("id_patterns", {}).get("invariant", r"^INV-")))
    severities = {"critical", "major", "minor"}
    check_types = {"test", "monitor", "manual"}
    ids: set[str] = set()
    for index, item in enumerate(items, 1):
        where = f"invariants.yml[{index}]"
        if not isinstance(item, dict):
            fail(f"{where}: запис не є обʼєктом")
            continue
        inv_id = str(item.get("id", ""))
        if not pattern.match(inv_id):
            fail(f"{where}: невалідний ID «{inv_id}»")
        if inv_id in ids:
            fail(f"{where}: повторений ID «{inv_id}»")
        ids.add(inv_id)
        domain = inv_id.split("-")[1] if inv_id.count("-") >= 2 else ""
        if domains and domain not in domains:
            fail(f"{where}: невідомий домен «{domain}» у {inv_id}")
        statement = item.get("statement")
        if not isinstance(statement, str) or len(statement) < 10:
            fail(f"{where}: немає змістовного statement")
        if item.get("severity") not in severities:
            fail(f"{where}: невідома серйозність «{item.get('severity')}»")
        check = item.get("check")
        if not isinstance(check, dict) or check.get("type") not in check_types:
            fail(f"{where}: немає валідного check.type")
            continue
        refs = [str(ref) for ref in (check.get("refs") or [])]
        for ref in refs:
            ref_path, separator, function = ref.partition("::")
            target = ROOT / ref_path
            if not target.exists():
                fail(f"{where}: файл перевірки не знайдено -> {ref_path}")
                continue
            if separator and not re.search(
                rf"^def {re.escape(function)}\(", target.read_text(encoding="utf-8"), re.M
            ):
                fail(f"{where}: функція перевірки не знайдена -> {ref}")
        test_exception = item.get("test_exception")
        if test_exception is not None and (
            not isinstance(test_exception, str) or len(test_exception.strip()) < 10
        ):
            fail(f"{where}: test_exception мусить бути змістовним поясненням")
        if check.get("type") == "test" and not refs and not test_exception:
            fail(f"{where}: check.type: test без refs — додай перевірку або test_exception")
        for req in item.get("requirements") or []:
            if str(req) not in req_ids:
                fail(f"{where}: невідома вимога -> {req}")
        for adr in item.get("adr") or []:
            if str(adr) not in adr_ids:
                fail(f"{where}: невідомий ADR -> {adr}")
    ok(f"інваріанти: {len(ids)} записів, ID і перевірки валідні")
    return ids


def check_test_traceability(requirements: dict[str, Any], invariants: dict[str, Any]) -> None:
    """Every test file listed by a requirement/invariant must mention its ID."""
    problems_before = len(problems)

    def check_ids(item: dict[str, Any], item_id: str, refs: list[str]) -> None:
        for ref in refs:
            file_part = str(ref).split("::")[0]
            if not file_part.startswith("tests/"):
                continue
            path = ROOT / file_part
            if not path.exists():
                continue  # the missing-file error is reported by the registry check
            if item_id not in path.read_text(encoding="utf-8"):
                fail(f"{item_id}: тест {file_part} не посилається на ID")

    for item in requirements.get("requirements") or []:
        if isinstance(item, dict):
            check_ids(item, str(item.get("id", "")), list(item.get("tests") or []))
    for item in invariants.get("invariants") or []:
        if isinstance(item, dict):
            check = item.get("check") or {}
            check_ids(item, str(item.get("id", "")), list(check.get("refs") or []))
    if len(problems) == problems_before:
        ok("трасування: тести посилаються на свої REQ/INV")


ADR_STATUS_RE = re.compile(r"\|\s*Статус\s*\|\s*`([a-z]+)`")
ADR_DATE_RE = re.compile(r"\|\s*Дата\s*\|\s*(\d{4}-\d{2}-\d{2})")
ADR_REQUIRED_SECTIONS = ("## Контекст", "## Рішення", "## Наслідки")


def check_adrs(naming: dict[str, Any]) -> set[str]:
    folder = DOCS / "05-decisions"
    allowed = set(naming.get("adr_statuses", []))
    pattern = re.compile(str(naming.get("file_naming", {}).get("adr", r"^ADR-\d{4}-")))
    adr_ids: set[str] = set()
    for path in sorted(folder.glob("*.md")):
        if path.name == "README.md":
            continue
        if not pattern.match(path.name):
            fail(f"{rel(path)}: імʼя файлу не відповідає шаблону ADR-NNNN-nazva.md")
            continue
        raw = path.read_text(encoding="utf-8")
        adr_id = f"ADR-{path.name[4:8]}"
        adr_ids.add(adr_id)
        first_line = raw.splitlines()[0] if raw else ""
        if not first_line.startswith(f"# {adr_id}."):
            fail(f"{rel(path)}: заголовок мусить бути «# {adr_id}. Назва»")
        status = ADR_STATUS_RE.search(raw)
        if status is None:
            fail(f"{rel(path)}: немає рядка «| Статус | `...` |»")
        elif status.group(1) not in allowed:
            fail(f"{rel(path)}: невідомий статус ADR «{status.group(1)}»")
        if ADR_DATE_RE.search(raw) is None:
            fail(f"{rel(path)}: немає рядка «| Дата | РРРР-ММ-ДД |»")
        for section in ADR_REQUIRED_SECTIONS:
            if section not in raw:
                fail(f"{rel(path)}: немає розділу «{section}»")
    ok(f"ADR: {len(adr_ids)} рішень, формат валідний")
    return adr_ids


def check_references(
    pages: dict[Path, Page],
    req_ids: set[str],
    inv_ids: set[str],
    adr_ids: set[str],
) -> None:
    """Every REQ/INV/ADR mentioned in prose must be defined."""
    unknown: list[str] = []
    for page in pages.values():
        for req in REQ_ID_RE.findall(page.raw):
            if req not in req_ids:
                unknown.append(f"{rel(page.path)}: невідома вимога {req}")
        for inv in INV_ID_RE.findall(page.raw):
            if inv not in inv_ids:
                unknown.append(f"{rel(page.path)}: невідомий інваріант {inv}")
        for adr in ADR_ID_RE.findall(page.raw):
            if adr not in adr_ids:
                unknown.append(f"{rel(page.path)}: невідоме рішення {adr}")
    for item in unknown:
        fail(item)
    if not unknown:
        ok("перехресні посилання: усі REQ/INV/ADR визначені")


# ---------------------------------------------------------------- терміни


def load_terms() -> set[str]:
    if not TERMS.exists():
        warn("terminology/terms.yaml відсутній — перевірку термінів пропущено")
        return set()
    data = load_yaml(TERMS) or {}
    terms = data.get("terms")
    ids: set[str] = set()
    if isinstance(terms, list):
        for item in terms:
            if isinstance(item, dict) and item.get("id"):
                ids.add(str(item["id"]))
    return ids


def check_terms(pages: dict[Path, Page], known: set[str]) -> None:
    used: set[str] = set()
    for page in pages.values():
        used.update(TERM_RE.findall(page.raw))
    unknown = sorted(term for term in used if term not in known)
    if unknown:
        warn("терміни, яких ще немає в реєстрі (додати на кроці 2): " + ", ".join(unknown))
    ok(f"терміни: {len(used)} унікальних згадок, реєстр має {len(known)}")


def check_banned(pages: dict[Path, Page], naming: dict[str, Any]) -> None:
    banned = naming.get("banned_synonyms") or []
    if not banned:
        return
    allowed_files = {(DOCS / "00-glossary.md").resolve()}
    found = 0
    for page in pages.values():
        historical = {"05-decisions", "07-history"}
        if page.path.resolve() in allowed_files or historical & set(page.path.parts):
            continue
        lowered = page.text.lower()
        for entry in banned:
            word = str(entry.get("term", "")).lower()
            if word and word in lowered:
                found += 1
                fail(
                    f"{rel(page.path)}: заборонений синонім «{entry.get('term')}» "
                    f"-> «{entry.get('official')}»"
                )
    if not found:
        ok("назви: заборонених синонімів немає")


# ---------------------------------------------------------------- генерація

GENERATED_MARK = "<!-- GENERATED by tools/doc_contract.py --write; не редагувати вручну -->"


def render_requirements(data: dict[str, Any]) -> str:
    items = data.get("requirements") or []
    by_status: dict[str, int] = {}
    by_coverage: dict[str, int] = {}
    exceptions = 0
    for item in items:
        status = str(item.get("status"))
        by_status[status] = by_status.get(status, 0) + 1
        if item.get("coverage"):
            cov = str(item.get("coverage"))
            by_coverage[cov] = by_coverage.get(cov, 0) + 1
        if item.get("test_exception"):
            exceptions += 1
    summary = f"Усього вимог: **{len(items)}** · " + " · ".join(
        f"`{status}`: {count}" for status, count in sorted(by_status.items())
    )
    if by_coverage:
        summary += " · покриття: " + " · ".join(
            f"`{cov}`: {count}" for cov, count in sorted(by_coverage.items())
        )
    if exceptions:
        summary += f" · винятків від тестів: {exceptions}"
    lines = [
        GENERATED_MARK,
        "",
        "# Матриця «вимога -> тест»",
        "",
        "Джерело: [`docs/_data/requirements.yml`](../../_data/requirements.yml).",
        "Регенерація: `uv run python tools/doc_contract.py --write`.",
        "",
        summary,
        "",
        "| ID | Вимога | Статус | Покриття | Тести | Рішення | Примітки |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in items:
        tests = ", ".join(f"`{str(test).split('::')[0]}`" for test in (item.get("tests") or []))
        adrs = ", ".join(str(adr) for adr in (item.get("adr") or []))
        notes_parts = [str(item.get("notes") or "")]
        if item.get("test_exception"):
            notes_parts.append(f"Виняток від тесту: {item['test_exception']}")
        notes = " ".join(part for part in notes_parts if part).replace("|", "/") or "—"
        lines.append(
            "| {id} | {title} | `{status}` | `{coverage}` | {tests} | {adrs} | {notes} |".format(
                id=item.get("id"),
                title=str(item.get("title", "")).replace("|", "/"),
                status=item.get("status"),
                coverage=item.get("coverage") or "—",
                tests=tests or "—",
                adrs=adrs or "—",
                notes=notes,
            )
        )
    return "\n".join(lines) + "\n"


def render_invariants(data: dict[str, Any]) -> str:
    items = data.get("invariants") or []
    lines = [
        GENERATED_MARK,
        "",
        "# Інваріанти системи",
        "",
        "Джерело: [`docs/_data/invariants.yml`](../../_data/invariants.yml).",
        "Регенерація: `uv run python tools/doc_contract.py --write`.",
        "",
        "| ID | Твердження | Область | Серйозність | Перевірка | Вимоги |",
        "|---|---|---|---|---|---|",
    ]
    for item in items:
        check = item.get("check") or {}
        refs = ", ".join(f"`{ref}`" for ref in (check.get("refs") or []))
        reqs = ", ".join(str(req) for req in (item.get("requirements") or []))
        check_cell = f"`{check.get('type')}` {refs}".strip()
        if item.get("test_exception"):
            check_cell += f"; виняток: {item['test_exception']}".replace("|", "/")
        lines.append(
            "| {id} | {statement} | {scope} | `{severity}` | {check_cell} | {reqs} |".format(
                id=item.get("id"),
                statement=str(item.get("statement", "")).replace("|", "/"),
                scope=str(item.get("scope", "")).replace("|", "/"),
                severity=item.get("severity"),
                check_cell=check_cell,
                reqs=reqs or "—",
            )
        )
    return "\n".join(lines) + "\n"


def sync_generated(requirements: dict[str, Any], invariants: dict[str, Any], write: bool) -> None:
    GENERATED.mkdir(parents=True, exist_ok=True)
    targets = {
        GENERATED / "requirements-matrix.md": render_requirements(requirements),
        GENERATED / "invariants.md": render_invariants(invariants),
    }
    stale: list[str] = []
    for path, expected in targets.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if write:
            if current != expected:
                path.write_text(expected, encoding="utf-8", newline="\n")
                print(f"  written {rel(path)}")
            continue
        if current is None:
            fail(f"{rel(path)}: відсутня згенерована сторінка (запусти --write)")
        elif current != expected:
            stale.append(rel(path))
    if stale:
        fail("згенеровані сторінки застарілі (запусти --write): " + ", ".join(stale))
    elif not write:
        ok(f"генеровані сторінки: {len(targets)} актуальні")


def i18n_pages() -> dict[str, str]:
    """SHA-256 of every Ukrainian source page (translation baseline, ADR-0007)."""
    pages: dict[str, str] = {}
    for path in sorted(DOCS.rglob("*.md")):
        relative = path.relative_to(DOCS).as_posix()
        if relative.startswith("en/"):
            continue
        pages[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return pages


def render_i18n_status(pages: dict[str, str]) -> str:
    payload: dict[str, Any] = {
        "schema_version": 1,
        "source_language": "uk",
        "translations": {},
        "pages": pages,
    }
    text = yaml.safe_dump(payload, allow_unicode=True, sort_keys=True)
    return (
        "# Згенеровано tools/doc_contract.py --write; не редагувати вручну.\n"
        "# Базові хеші українських сторінок для майбутнього перекладу (ADR-0007).\n" + text
    )


def check_translation_parity() -> None:
    """When docs/en appears, every uk page needs its en twin and vice versa."""
    if not TRANSLATIONS.is_dir():
        ok("переклад: docs/en ще не створено (базові хеші зафіксовано)")
        return
    source = {relative for relative in i18n_pages()}
    translated = {
        path.relative_to(TRANSLATIONS).as_posix()
        for path in TRANSLATIONS.rglob("*.md")
    }
    missing = sorted(source - translated)
    extra = sorted(translated - source)
    if missing:
        fail(f"переклад: немає сторінок у docs/en ({len(missing)}): {', '.join(missing[:5])}")
    if extra:
        fail(f"переклад: зайві сторінки в docs/en ({len(extra)}): {', '.join(extra[:5])}")
    if not missing and not extra:
        ok(f"переклад: паритет docs/uk ↔ docs/en ({len(source)} сторінок)")


def sync_i18n_status(write: bool) -> None:
    """Write or verify docs/_data/i18n-status.yml (ADR-0007 layer 3)."""
    if not (MESSAGES_DIR / "uk.yml").exists():
        fail("каталог повідомлень відсутній: messages/uk.yml")
    expected = render_i18n_status(i18n_pages())
    current = I18N_STATUS.read_text(encoding="utf-8") if I18N_STATUS.exists() else None
    if write:
        if current != expected:
            I18N_STATUS.write_text(expected, encoding="utf-8", newline="\n")
            print(f"  written {rel(I18N_STATUS)}")
        return
    if current is None:
        fail("docs/_data/i18n-status.yml відсутній (запусти --write)")
    elif current != expected:
        fail("docs/_data/i18n-status.yml застарілий (запусти --write)")
    else:
        ok(f"i18n-status: {len(i18n_pages())} сторінок зафіксовано")
    check_translation_parity()


# ---------------------------------------------------------------- запуск


def main(argv: list[str]) -> int:
    write = "--write" in argv[1:]
    naming = load_yaml(DATA / "naming.yml") or {}
    requirements = load_yaml(DATA / "requirements.yml") or {}
    invariants = load_yaml(DATA / "invariants.yml") or {}
    statuses = set(naming.get("statuses", []))

    if write:
        print("0) генерація довідкових сторінок")
        sync_generated(requirements, invariants, write=True)

    print("1) структура, посилання, анкори")
    pages = {path.resolve(): Page(path) for path in doc_files()}
    if not pages:
        fail("docs/ не містить жодної сторінки")
    checked = check_links(pages)
    check_reachability(pages)
    if not any("посилання в нікуди" in item or "анкор" in item for item in problems):
        ok(f"посилання: перевірено {checked}, усі розвʼязні")

    print("2) блоки статусу")
    check_status_blocks(pages, statuses)

    print("3) рішення (ADR)")
    adr_ids = check_adrs(naming)

    print("4) реєстри")
    invariant_ids = known_ids(invariants, "invariants")
    req_ids = check_requirements(requirements, naming, adr_ids, invariant_ids)
    check_invariants(invariants, naming, adr_ids, req_ids)
    check_test_traceability(requirements, invariants)

    print("5) перехресні посилання")
    check_references(pages, req_ids, invariant_ids, adr_ids)

    print("6) терміни й назви")
    known_terms = load_terms()
    check_terms(pages, known_terms)
    check_banned(pages, naming)

    print("7) згенеровані сторінки")
    sync_generated(requirements, invariants, write)
    sync_i18n_status(write)

    print()
    if warnings:
        print(f"ПОПЕРЕДЖЕННЯ ({len(warnings)}):")
        for item in warnings:
            print("  -", item)
        print()
    if problems:
        print(f"ПРОБЛЕМИ ({len(problems)}):")
        for item in problems:
            print("  -", item)
        return 1
    print("КОНТРАКТ ДОКУМЕНТАЦІЇ ПРОЙДЕНО")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
