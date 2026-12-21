"""Знімок фікстур для тестів: живі дані парсера + синтетичні варіанти.

Запуск:  python tools/snapshot_fixtures.py
Пише у fixtures/ і fixtures/README.md з атрибуцією джерела й SHA.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from typing import Any

RAW = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/data/"
MAIN = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/main/"
OUT = "fixtures"

os.makedirs(OUT, exist_ok=True)
catalog: list[tuple[str, str, str, str]] = []


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "svitlosk-fixture-snapshot"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return bytes(r.read())


def canon_sha_bytes(obj: Any) -> str:
    s = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def save(name: str, obj: Any, source: str, note: str = "") -> None:
    path = os.path.join(OUT, name)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    sha = canon_sha_bytes(obj)
    catalog.append((name, source, sha, note))
    print(f"  ok {name:46} {sha[:16]}  {note}")


# ---------------------------------------------------------------- реальні дані
manifest = json.loads(fetch(RAW + "data/manifest.json").decode("utf-8"))
save("manifest.json", manifest, "data/manifest.json", "реальний маніфест")

REAL = {
    "emergency-today.json": "emergency/today",
    "emergency-tomorrow.json": "emergency/tomorrow",
    "planned-today.json": "planned/today",
    "planned-tomorrow.json": "planned/tomorrow",
    "gpv-today.json": "gpv/today",
    "gpv-tomorrow.json": "gpv/tomorrow",
}
real_loaded = {}
for local, key in REAL.items():
    meta = manifest["datasets"][key]
    obj = json.loads(fetch(RAW + meta["path"]).decode("utf-8"))
    real_loaded[key] = obj
    save(local, obj, meta["path"], f"статус {meta['status']}")

profile = json.loads(fetch(MAIN + "data/reference/community-profile.json").decode("utf-8"))
save(
    "community-profile.json",
    profile,
    "main/data/reference/community-profile.json",
    "довідник громади",
)

# ---------------------------------------------------------------- синтетичні
# Базу беремо серед тих наборів, де зараз Є події: інакше фікстури для тестів
# станів, is_overdue тощо вийдуть порожніми.
CANDIDATES = ["emergency/today", "emergency/tomorrow", "planned/today", "planned/tomorrow"]
base_key = next((k for k in CANDIDATES if real_loaded.get(k, {}).get("events")), None)
if base_key is None:
    raise SystemExit("У жодному адресному наборі немає подій — фікстури станів неможливо зробити")
print(f"  база для синтетичних адресних фікстур: {base_key}")
base_addr = json.loads(json.dumps(real_loaded[base_key]))

empty = json.loads(json.dumps(base_addr))
empty["events"] = []
empty["summary"] = {"total_events": 0, "active_or_upcoming": 0, "affected_settlements": 0}
save(
    "synthetic-address-empty-ok.json",
    empty,
    "похідна від " + base_key,
    "порожній валідний зріз: відсутність подій лише за ok",
)

waiting = json.loads(json.dumps(base_addr))
waiting["status"] = "waiting"
waiting["events"] = []
waiting["summary"] = {"total_events": 0, "active_or_upcoming": 0, "affected_settlements": 0}
save(
    "synthetic-address-waiting.json",
    waiting,
    "похідна від " + base_key,
    "штатне очікування: НЕ означає відсутність відключень",
)

canceled_active = json.loads(json.dumps(base_addr))
canceled_active["status"] = "canceled"
save(
    "synthetic-address-canceled-with-active.json",
    canceled_active,
    "похідна від " + base_key,
    "зріз canceled, але всередині є active — публікація заборонена, алерт високого рівня",
)

if base_addr["events"]:
    overdue = json.loads(json.dumps(base_addr))
    ev = overdue["events"][0]
    ev["state"] = "active"
    ev["is_overdue"] = True
    ev["ends_at"] = None
    save(
        "synthetic-address-overdue-open.json",
        overdue,
        "похідна від " + base_key,
        "is_overdue: true + ends_at: null → 'до відновлення'",
    )

# ГПВ-варіанти
gpv = real_loaded["gpv/today"]
ORDER = ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2"]

stub = json.loads(json.dumps(gpv))
stub["status"] = "waiting"
for k in ORDER:
    stub["subqueues"][k] = {"intervals": [], "grid_48": "1" * 48}
save(
    "synthetic-gpv-waiting.json",
    stub,
    "похідна від gpv/today",
    "технічна заглушка: 12 підчерг, grid_48 = 48 одиниць, intervals []",
)

unparsed = json.loads(json.dumps(gpv))
unparsed["unparsed_notice"] = "Неповний розбір першоджерела: 2 підчерги не розпізнано"
save(
    "synthetic-gpv-unparsed-notice.json",
    unparsed,
    "похідна від gpv/today",
    "unparsed_notice != null → відмова від рендера, алерт високого рівня",
)

seven = json.loads(json.dumps(gpv))
cells = ["1"] * 48
for p in range(7):  # рівно 7 серій по 3 слоти (1.5 год)
    s = 3 + p * 6
    cells[s : s + 3] = ["0"] * 3
grid = "".join(cells)
iv, start = [], None
for i, ch in enumerate(grid[:48]):
    if ch == "0" and start is None:
        start = i
    elif ch == "1" and start is not None:
        iv.append(
            {
                "from": f"{(start * 30) // 60:02d}:{(start * 30) % 60:02d}",
                "to": f"{(i * 30) // 60:02d}:{(i * 30) % 60:02d}",
            }
        )
        start = None
if start is not None:
    iv.append({"from": f"{(start * 30) // 60:02d}:{(start * 30) % 60:02d}", "to": "24:00"})
seven["subqueues"]["1.1"] = {"intervals": iv, "grid_48": grid[:48]}
save(
    "synthetic-gpv-seven-periods.json",
    seven,
    "похідна від gpv/today",
    "7 періодів на підчергу → відмова від генерації, чинне фото лишається",
)

full_outage = json.loads(json.dumps(gpv))
for k in ORDER:
    full_outage["subqueues"][k] = {
        "intervals": [{"from": "00:00", "to": "24:00"}],
        "grid_48": "0" * 48,
    }
save(
    "synthetic-gpv-full-day-outage.json",
    full_outage,
    "похідна від gpv/today",
    "48 нулів → «світла немає цілу добу», −24 год; заборонено показувати «Без відключень»",
)

# маніфест із підміненим SHA (для тесту перевірки цілісності)
bad = json.loads(json.dumps(manifest))
bad["datasets"]["emergency/today"]["sha256"] = "0" * 64
save(
    "synthetic-manifest-bad-sha.json",
    bad,
    "похідна від manifest.json",
    "SHA одного набору підмінено → freeze + алерт критичного рівня",
)

# ---------------------------------------------------------------- README
lines = [
    "# Фікстури для тестів",
    "",
    "Знімок живих даних `Parser-SvitloSk-2` і похідні від нього синтетичні варіанти.",
    "Згенеровано: `"
    + manifest.get("generated_at", "")
    + "` · маніфест `schema_version` = `"
    + manifest.get("schema_version", "")
    + "`",
    "",
    "Оновлення: `python tools/snapshot_fixtures.py`. SHA нижче — **канонічний** SHA-256",
    "(алгоритм §2.4 ТЗ), не хеш файла на диску.",
    "",
    "| Файл | Джерело | Канонічний SHA-256 | Призначення |",
    "|---|---|---|---|",
]
for name, source, sha, note in catalog:
    lines.append(f"| `{name}` | `{source}` | `{sha[:24]}…` | {note} |")
lines += [
    "",
    "## Атрибуція",
    "",
    "Реальні файли — це опубліковані артефакти `Parser-SvitloSk-2` "
    "(гілка `data`, профіль з `main`).",
    "Синтетичні варіанти отримані детермінованою модифікацією реальних і не є даними парсера.",
    "Перед прийманням фікстури перевіряються на актуальність проти живого маніфесту.",
]
with open(os.path.join(OUT, "README.md"), "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(lines) + "\n")

print(f"\nвсього фікстур: {len(catalog)}")
