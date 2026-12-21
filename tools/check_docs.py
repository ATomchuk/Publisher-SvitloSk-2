"""Перевірка цілісності пакета Publisher-SvitloSk-2.

Запуск:  python tools/check_docs.py
Код виходу: 0 — усе гаразд, 1 — є проблеми.

Перевіряє:
  1. склад пакета: рівно дозволені файли в корені;
  2. самодостатність: заборонені маркери залежності;
  3. дизайн-пакет: MANIFEST, golden-еталони, розміри з design.json;
  4. канонічний JSON + SHA-256: два нормативні вектори;
  5. 4 машинні схеми: наявність і правильні $id;
  6. фікстури: обов'язковий набір на місці, без повторних ключів;
  7. приклад із Додатка A структурно валідний;
  8. внутрішні посилання в документах ведуть на наявні файли.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

problems: list[str] = []


def fail(msg: str) -> None:
    problems.append(msg)


def ok(msg: str) -> None:
    print(f"  ok   {msg}")


README = "README.md"
DOCS_INDEX = "docs/README.md"
DESIGN_PAGE = "docs/06-design/design-package.md"
CHANGELOG_PAGE = "docs/07-history/changelog.md"
FEED_PAGE = "docs/02-spec/data-feed.md"
SCHEMAS_DIR = "schemas"
DAILY = os.path.join(SCHEMAS_DIR, "DATA_FEED_DAILY_v1.schema.json")
META = os.path.join(SCHEMAS_DIR, "DATA_FEED_META_v2.schema.json")
STATE = os.path.join(SCHEMAS_DIR, "STATE_v2.schema.json")
REPORT = os.path.join(SCHEMAS_DIR, "RUN_REPORT_v1.schema.json")

# ------------------------------------------------------------------ 1
print("1) склад пакета")
ALLOWED_ROOT = {
    README,
    ".gitignore",
    ".gitattributes",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
}
ALLOWED_DIRS = {
    "design",
    "fixtures",
    "tools",
    "_archive",
    ".git",
    "tmp",
    "terminology",
    "docs",
    ".venv",
    "venv",
    ".opencode",
    "src",
    "tests",
    "schemas",
    "messages",
    ".github",
    ".ruff_cache",
    ".mypy_cache",
    ".pytest_cache",
    "moderation-worker",
    "temp",
}
for entry in sorted(os.listdir(".")):
    if os.path.isdir(entry):
        if entry not in ALLOWED_DIRS:
            fail(f"зайвий каталог у корені: {entry}")
    elif entry not in ALLOWED_ROOT:
        fail(f"зайвий файл у корені: {entry}")
REQUIRED = [README, DOCS_INDEX, DESIGN_PAGE, CHANGELOG_PAGE, DAILY, META, STATE, REPORT]
for f in REQUIRED:
    if not os.path.exists(f):
        fail(f"відсутній обов'язковий файл: {f}")
if not any(p.startswith(("зайвий", "відсутній")) for p in problems):
    ok(
        f"корінь містить рівно {len(REQUIRED)} обов'язкових файлів + "
        "design/, fixtures/, tools/, _archive/, tmp/, .git/, terminology/, docs/, "
        "messages/, .opencode/, temp/ (інструкції власника)"
    )

# ------------------------------------------------------------------ 2
print("2) самодостатність документів")
FORBIDDEN = [
    "PWA",
    "pwa:",
    "cutover",
    "Cutover",
    "старий паблішер",
    "старого паблішера",
    "старому паблішеру",
    "OutagesSk",
    "realtomchuk-source/SvitloSk",
    "@pwa",
]
ALLOW_MARKERS = ["Редакція 1.0", "редакції 1.0", "Редакція 1.1", "редакції 1.1"]
# docs/07-history/ і docs/05-decisions/ свідомо не скануються: там історія
# (старі назви PWA/cutover згадані як виправлені дефекти).
for path in [README, DOCS_INDEX, DESIGN_PAGE, FEED_PAGE]:
    if not os.path.exists(path):
        continue
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if any(m in line for m in ALLOW_MARKERS):
            continue
        for bad in FORBIDDEN:
            if bad in line:
                fail(f"{path}:{i}: заборонений маркер «{bad}» -> {line.strip()[:110]}")
if not any("заборонений маркер" in p for p in problems):
    ok("заборонених маркерів немає")

# ------------------------------------------------------------------ 3
print("3) дизайн-пакет")
manifest = [
    line.split()
    for line in Path("design/MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    if line.strip()
]
if len(manifest) != 15:
    fail(f"MANIFEST: очікувалося 15 записів, знайдено {len(manifest)}")
bad_count = 0
for h, name in manifest:
    p = os.path.join("design", name)
    if not os.path.exists(p):
        fail(f"MANIFEST: файл відсутній {name}")
        bad_count += 1
        continue
    if hashlib.sha256(Path(p).read_bytes()).hexdigest() != h:
        fail(f"MANIFEST: хеш не збігається для {name}")
        bad_count += 1
if not bad_count:
    ok(f"MANIFEST: {len(manifest)}/{len(manifest)} хешів збігаються")

params = json.loads(Path("design/golden/fixtures/render-params.json").read_text(encoding="utf-8"))
bad_count = 0
for name, meta in params.items():
    if not isinstance(meta, dict) or "expected_sha256" not in meta:
        continue
    p = os.path.join("design/golden", name)
    if not os.path.exists(p):
        fail(f"golden: файл відсутній {name}")
        bad_count += 1
        continue
    if hashlib.sha256(Path(p).read_bytes()).hexdigest() != meta["expected_sha256"]:
        fail(f"golden: хеш не збігається для {name}")
        bad_count += 1
if not bad_count:
    total_golden = sum(1 for v in params.values() if isinstance(v, dict))
    ok(f"golden: {total_golden}/{total_golden} еталони збігаються з render-params.json")

try:
    from PIL import Image

    # Expected sizes come from design.json canvases (single source of truth);
    # a hardcoded copy here drifted once already (2464 -> 2308 in design 1.6).
    design_doc = json.loads(Path("design", "design.json").read_text(encoding="utf-8"))
    canvases = design_doc.get("canvases") or {}
    expectations = [
        ("gpv-today.png", "gpv_graphic"),
        ("gpv-tomorrow.png", "gpv_graphic"),
        ("cover-today.png", "journal_cover"),
        ("cover-tomorrow.png", "journal_cover"),
        ("status-active.png", "status_card"),
        ("status-clarifying.png", "status_card"),
        ("status-unavailable.png", "status_card"),
        ("cover-facebook-today.png", "facebook_cover"),
        ("cover-facebook-tomorrow.png", "facebook_cover"),
        ("carousel-today-01-cover.png", "facebook_carousel_card"),
        ("carousel-today-02-queues-1.png", "facebook_carousel_card"),
        ("carousel-today-03-queues-2.png", "facebook_carousel_card"),
        ("carousel-today-04-queues-3.png", "facebook_carousel_card"),
        ("carousel-tomorrow-01-cover.png", "facebook_carousel_card"),
        ("carousel-tomorrow-02-queues-1.png", "facebook_carousel_card"),
        ("carousel-tomorrow-03-queues-2.png", "facebook_carousel_card"),
        ("carousel-tomorrow-04-queues-3.png", "facebook_carousel_card"),
    ]
    problems_before = len(problems)
    for name, canvas_key in expectations:
        canvas = canvases.get(canvas_key)
        if not isinstance(canvas, dict) or "width" not in canvas or "height" not in canvas:
            fail(f"golden: у design.json немає полотна {canvas_key} для {name}")
            continue
        size = (canvas["width"], canvas["height"])
        mode = canvas.get("color_mode", "RGB")
        im = Image.open(os.path.join("design/golden", name))
        if im.size != size or im.mode != mode:
            fail(f"golden: {name} має {im.size}/{im.mode}, очікувалося {size}/{mode}")
    if len(problems) == problems_before:
        ok("golden: розміри й режим RGB відповідають специфікації")
except ImportError:
    print("       (Pillow відсутній — перевірку розмірів golden пропущено)")

# ------------------------------------------------------------------ 4
print("4) канонічний JSON + SHA-256")
VECTORS = [
    (
        {"b": 1, "a": "\u0407", "c": [True, None]},
        "73dd12a29c0c040fb03a50c9fdcc701e23ed462d07177e3c7a7327c1db51d6c7",
    ),
    (
        {"schema_version": "1.0", "status": "ok", "events": [], "summary": {"total_events": 0}},
        "77c0af07186a663dbdb68068cae79766bd64ed02867cbf63a733974bf6692032",
    ),
]
for payload, expected in VECTORS:
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if hashlib.sha256(canon.encode("utf-8")).hexdigest() != expected:
        fail(f"канонічний вектор: не збігається {expected[:16]}…")
if not any("канонічний вектор" in p for p in problems):
    ok("канонічні вектори: 2/2 збігаються побайтово")

# ------------------------------------------------------------------ 5
print("5) машинні схеми")
SCHEMAS = {
    DAILY: "urn:svitlosk:feed:daily:v1",
    META: "urn:svitlosk:feed:daily-meta:v2",
    STATE: "urn:svitlosk:publisher:state:v2",
    REPORT: "urn:svitlosk:publisher:run-report:v1",
}
for name, uid in SCHEMAS.items():
    if not os.path.exists(name):
        continue
    try:
        s = json.loads(Path(name).read_text(encoding="utf-8"))
    except Exception as exc:
        fail(f"схема {name}: не валідний JSON — {exc}")
        continue
    if s.get("$id") != uid:
        fail(f"схема {name}: $id = {s.get('$id')}, очікувалося {uid}")
    if s.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        fail(f"схема {name}: неочікуваний $schema")
if not any(p.startswith("схема") for p in problems):
    ok(f"схеми: {len(SCHEMAS)}/4 на місці, $id правильні")

TERMINOLOGY_FILES = [
    "terminology/terms.yaml",
    "terminology/terms.schema.json",
    "terminology/README.md",
    "terminology/naming-rules.md",
    "docs/terminology.md",
    "tools/term_lint.py",
    "tools/term_render.py",
]
missing_terms = [f for f in TERMINOLOGY_FILES if not os.path.exists(f)]
if missing_terms:
    fail(f"термінологія: відсутні файли {missing_terms}")
else:
    try:
        ts = json.loads(Path("terminology/terms.schema.json").read_text(encoding="utf-8"))
        expected_ts_id = "urn:svitlosk:publisher:terminology:terms:v1"
        if ts.get("$id") != expected_ts_id:
            fail(f"термінологія: $id = {ts.get('$id')}, очікувалося {expected_ts_id}")
    except Exception as exc:
        fail(f"термінологія: не валідний JSON схеми реєстру — {exc}")
if not any(p.startswith("термінологія") for p in problems):
    n_terms = len(TERMINOLOGY_FILES)
    ok(f"термінологія: {n_terms}/{n_terms} файлів реєстру й інструментів на місці")

root_dupes = [
    os.path.basename(name)
    for name in (DAILY, META, STATE, REPORT)
    if os.path.exists(os.path.basename(name))
]
if root_dupes:
    fail(f"схеми: у корені залишилися дублікати {root_dupes}; єдиний дім — schemas/")
else:
    ok("схеми: єдиний дім schemas/, дублікатів у корені немає")

# ------------------------------------------------------------------ 6
print("6) фікстури")
FIXTURES = [
    "manifest.json",
    "synthetic-manifest-bad-sha.json",
    "emergency-today.json",
    "emergency-tomorrow.json",
    "planned-today.json",
    "planned-tomorrow.json",
    "synthetic-address-empty-ok.json",
    "synthetic-address-waiting.json",
    "synthetic-address-canceled-with-active.json",
    "synthetic-address-overdue-open.json",
    "gpv-today.json",
    "gpv-tomorrow.json",
    "synthetic-gpv-waiting.json",
    "synthetic-gpv-unparsed-notice.json",
    "synthetic-gpv-seven-periods.json",
    "synthetic-gpv-full-day-outage.json",
    "community-profile.json",
    "state-example.json",
    "README.md",
]
missing = [f for f in FIXTURES if not os.path.exists(os.path.join("fixtures", f))]
if missing:
    fail(f"фікстури: відсутні {missing}")
else:
    ok(f"фікстури: {len(FIXTURES)}/{len(FIXTURES)} на місці")


def no_dup(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for k, v in pairs:
        if k in seen:
            raise ValueError(f"повторний ключ {k}")
        seen[k] = v
    return seen


for f in FIXTURES:
    if not f.endswith(".json"):
        continue
    p = os.path.join("fixtures", f)
    try:
        json.loads(Path(p).read_text(encoding="utf-8"), object_pairs_hook=no_dup)
    except Exception as exc:
        fail(f"фікстура {f}: {exc}")

# перевірка вмісту ключових фікстур
try:
    sev = json.loads(Path("fixtures/synthetic-gpv-seven-periods.json").read_text(encoding="utf-8"))
    n = len(sev["subqueues"]["1.1"]["intervals"])
    if n != 7:
        fail(f"фікстура 7 періодів: очікувалося 7, знайдено {n}")
    full = json.loads(
        Path("fixtures/synthetic-gpv-full-day-outage.json").read_text(encoding="utf-8")
    )
    if set(full["subqueues"]["1.1"]["grid_48"]) != {"0"}:
        fail("фікстура 48 нулів: grid_48 має бути з самих нулів")
    ca = json.loads(
        Path("fixtures/synthetic-address-canceled-with-active.json").read_text(encoding="utf-8")
    )
    if ca["status"] != "canceled" or not any(e["state"] == "active" for e in ca["events"]):
        fail("фікстура canceled-with-active: очікувався статус canceled і подія active")
    st = json.loads(Path("fixtures/state-example.json").read_text(encoding="utf-8"))
    for field in (
        "schema_version",
        "cover_published_date",
        "last_successful_runs",
        "last_rotation_date",
        "day_log",
        "materials",
    ):
        if field not in st:
            fail(f"state-example: бракує поля {field}")
    if not any("фікстура" in p or "state-example" in p for p in problems):
        ok("фікстури: вміст ключових перевірено (7 періодів, 48 нулів, canceled+active, стан)")
except Exception as exc:
    fail(f"перевірка вмісту фікстур: {exc}")

# ------------------------------------------------------------------ 7
print("7) приклад із Додатка A")
feed_text = Path(FEED_PAGE).read_text(encoding="utf-8")
m = re.search(r"## Додаток A\..*?```json\n(.*?)```", feed_text, re.S)
if not m:
    fail("Додаток A: не знайдено json-блоку")
else:
    try:
        example = json.loads(m.group(1), object_pairs_hook=no_dup)
    except Exception as exc:
        fail(f"Додаток A: {exc}")
        example = None
    if example:
        schema = json.loads(Path(DAILY).read_text(encoding="utf-8"))
        required = schema.get("required", [])
        missing = [k for k in required if k not in example]
        if missing:
            fail(f"Додаток A: бракує кореневих полів {missing}")
        ev_req = schema["$defs"]["event"]["required"]
        loc_req = schema["$defs"]["locality"]["required"]
        n_ev = 0
        for day in example.get("days", []):
            for dl in ("date", "label", "status", "localities"):
                if dl not in day:
                    fail(f"Додаток A: у day бракує {dl}")
            for loc in day.get("localities", []):
                miss = [k for k in loc_req if k not in loc]
                if miss:
                    fail(f"Додаток A: у locality бракує {miss}")
                for ev in loc.get("events", []):
                    n_ev += 1
                    miss = [k for k in ev_req if k not in ev]
                    if miss:
                        fail(f"Додаток A: у event бракує {miss}")
                        continue
                    streets = ev.get("streets", [])
                    if not all(isinstance(s, str) for s in streets):
                        fail(f"Додаток A: streets має бути масивом рядків ({ev['id']})")
                    if ev["time_status"] == "until_restored" and ev.get("ends_at") is not None:
                        fail(f"Додаток A: until_restored з ends_at != null ({ev['id']})")
                    if ev["time_status"] == "scheduled" and not isinstance(ev.get("ends_at"), str):
                        fail(f"Додаток A: scheduled без рядкового ends_at ({ev['id']})")
        if not any("Додаток A" in p for p in problems):
            ok(f"Додаток A: структурно валідний (подій: {n_ev})")

# ------------------------------------------------------------------ 8
print("8) внутрішні посилання")
print("       делеговано tools/doc_contract.py: посилання й анкори в docs/,")
print("       включно з кириличними іменами файлів і якорями розділів")

# ------------------------------------------------------------------ підсумок
print()
if problems:
    print(f"ПРОБЛЕМИ ({len(problems)}):")
    for p in problems:
        print("  -", p)
    sys.exit(1)
print("УСІ ПЕРЕВІРКИ ПРОЙДЕНО")
