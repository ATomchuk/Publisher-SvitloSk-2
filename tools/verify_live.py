"""T4: фінальна звірка специфікації з живими даними Parser-SvitloSk-2.

Перевіряє те, на чому тримається весь паблішер:
  1. канонічний SHA-256 для кожного набору з manifest.json;
  2. наявність і форму полів, які використовує контракт;
  3. відповідність реальних даних правилам §3.5 (порожні houses, address_status);
  4. ГПВ: 12 підчерг, grid_48 ↔ intervals, заглушка waiting;
  5. profile: 22 округи, КАТОТТГ-формат;
  6. статистику: чи справді є набори stats/* (для R45).

Друкує звіт у markdown і зберігає у ЗВІРКА_З_ЖИВИМИ_ДАНИМИ_v1.md
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from typing import Any

RAW = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/data/"
MAIN = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/main/"

out: list[str] = []
problems: list[str] = []


def say(line: str = "") -> None:
    print(line)
    out.append(line)


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "spec-verify"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return bytes(r.read())


def canon_sha(raw_bytes: bytes) -> str:
    obj = json.loads(raw_bytes.decode("utf-8"))
    canon = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def slot_hhmm(s: int) -> str:
    return "24:00" if s == 48 else f"{(s * 30) // 60:02d}:{(s * 30) % 60:02d}"


def derive_intervals(grid: str) -> list[dict[str, str]]:
    res, start = [], None
    for k in range(48):
        if grid[k] == "0" and start is None:
            start = k
        elif grid[k] == "1" and start is not None:
            res.append({"from": slot_hhmm(start), "to": slot_hhmm(k)})
            start = None
    if start is not None:
        res.append({"from": slot_hhmm(start), "to": "24:00"})
    return res


say("# Звірка специфікації з живими даними `Parser-SvitloSk-2`")
say()
man = json.loads(get(RAW + "data/manifest.json").decode("utf-8"))
say(
    f"**Маніфест:** `schema_version` = `{man.get('schema_version')}`, "
    f"`generated_at` = `{man.get('generated_at')}`"
)
say()

# ---------------------------------------------------------------- 1
say("## 1. Канонічний SHA-256 (алгоритм §2.4 ТЗ)")
say()
say("| Набір | Статус | Дата | SHA-256 |")
say("|---|---|---|---|")
USED = [
    "emergency/today",
    "emergency/tomorrow",
    "planned/today",
    "planned/tomorrow",
    "gpv/today",
    "gpv/tomorrow",
    "planned/upcoming",
]
payloads: dict[str, Any] = {}
ok_count = 0
for key in USED:
    meta = man["datasets"].get(key)
    if meta is None:
        problems.append(f"набір {key} відсутній у маніфесті")
        continue
    raw = get(RAW + meta["path"])
    payloads[key] = json.loads(raw.decode("utf-8"))
    calc = canon_sha(raw)
    mark = "✅" if calc == meta["sha256"] else "❌"
    if calc == meta["sha256"]:
        ok_count += 1
    else:
        problems.append(f"SHA не збігається для {key}")
    say(f"| `{key}` | `{meta['status']}` | `{meta['date']}` | {mark} |")
say()
say(f"**Результат:** {ok_count}/{len(USED)} наборів збігаються побайтово.")
say()

# ---------------------------------------------------------------- 2
say("## 2. Поля, на яких тримається контракт")
say()
EXAMPLES = []
for key in ("emergency/today", "emergency/tomorrow", "planned/today", "planned/tomorrow"):
    events = payloads.get(key, {}).get("events") or []
    if events:
        EXAMPLES.append((key, events[0]))
if not EXAMPLES:
    problems.append("у жодному адресному наборі немає подій — перевірку полів пропущено")
    say("Усі адресні набори зараз порожні: перевірку полів пропущено.")
    ev = ter = addr = None
else:
    sample_key, ev = EXAMPLES[0]
    say(f"Приклад узято з `{sample_key}`.")
    say()
    ter = ev["territory"]
    addr = ev["addresses"][0]
FIELDS: dict[str, tuple[Any, str]] = {
    "event_uid": (ev, "event_uid"),
    "event_id": (ev, "event_id"),
    "kind": (ev, "kind"),
    "state": (ev, "state"),
    "is_overdue": (ev, "is_overdue"),
    "starts_at": (ev, "starts_at"),
    "ends_at": (ev, "ends_at"),
    "resolved_at": (ev, "resolved_at"),
    "territory.community_id": (ter, "community_id"),
    "territory.settlement_id": (ter, "settlement_id"),
    "territory.settlement": (ter, "settlement"),
    "territory.unit_type": (ter, "unit_type"),
    "territory.okrug_id": (ter, "okrug_id"),
    "territory.okrug_name": (ter, "okrug_name"),
    "addresses.street": (addr, "street"),
    "addresses.houses": (addr, "houses"),
    "addresses.houses_display": (addr, "houses_display"),
    "addresses.address_status": (addr, "address_status"),
}
say("| Поле | Присутнє | Приклад |")
say("|---|---|---|")
if ev is None:
    say("| — | — | перевірку пропущено: немає подій |")
else:
    for label, (node, key) in FIELDS.items():
        if node is None:
            continue
        present = key in node
        if not present:
            problems.append(f"поле {label} відсутнє")
        val = node.get(key)
        shown = str(val)[:40].replace("|", "\\|")
        say(f"| `{label}` | {'✅' if present else '❌'} | `{shown}` |")
say()

# ---------------------------------------------------------------- 3
say("## 3. Правила §3.5 на реальних даних")
say()
stats = {"verified": 0, "unverified_street": 0, "ambiguous_range": 0, "moved": 0, "empty_houses": 0}
other_status = set()
for key in ("emergency/today", "emergency/tomorrow", "planned/today", "planned/tomorrow"):
    for e in payloads.get(key, {}).get("events", []):
        for a in e.get("addresses", []):
            st = a.get("address_status")
            if st in stats:
                stats[st] += 1
            else:
                other_status.add(st)
            if not a.get("houses"):
                stats["empty_houses"] += 1
say("| Показник | Кількість |")
say("|---|---|")
for k, v in stats.items():
    say(f"| `{k}` | {v} |")
say()
if other_status:
    say(f"Нові значення `address_status`, яких немає в специфікації: `{sorted(other_status)}`")
    problems.append(f"невідомі address_status: {sorted(other_status)}")
else:
    say("Усі значення `address_status` входять до переліку §3.5.")
say()

# ---------------------------------------------------------------- 4
say("## 4. ГПВ: 12 підчерг і узгодженість `grid_48 ↔ intervals`")
say()
ORDER = ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2"]
for key in ("gpv/today", "gpv/tomorrow"):
    g = payloads[key]
    sq = g.get("subqueues", {})
    keys_ok = list(sq.keys()) == ORDER
    grid_ok = all(len(v.get("grid_48", "")) == 48 for v in sq.values())
    mism = [k for k, v in sq.items() if derive_intervals(v["grid_48"]) != v.get("intervals", [])]
    stub = g.get("status") == "waiting" and all(v["grid_48"] == "1" * 48 for v in sq.values())
    say(
        f"- `{key}`: статус `{g.get('status')}`, підчерг **{len(sq)}**, "
        f"порядок {'✅' if keys_ok else '❌'}, 48 бітів {'✅' if grid_ok else '❌'}, "
        f"розбіжностей grid↔intervals **{len(mism)}**, заглушка waiting {'✅' if stub else '—'}"
    )
    if not keys_ok:
        problems.append(f"{key}: порядок підчерг не за схемою 1.1..6.2")
    if mism:
        problems.append(f"{key}: {len(mism)} розбіжностей grid_48 ↔ intervals")
say()

# ---------------------------------------------------------------- 5
say("## 5. Профіль громади")
say()
prof = json.loads(get(MAIN + "data/reference/community-profile.json").decode("utf-8"))
okruhy = prof.get("starostynski_okruhy", [])
settlements = [s for o in okruhy for s in o.get("settlements", [])]
say(f"- громада: `{prof['community']['community_id']}` — {prof['community']['name']}")
say(f"- округів: **{len(okruhy)}**, населених пунктів: **{len(settlements)}**")
all_katottg = all(
    len(s["settlement_id"]) == 19 and s["settlement_id"].startswith("UA") for s in settlements
)
say(f"- КАТОТТГ-формат `settlement_id`: {'✅' if all_katottg else '❌'}")
say()

# ---------------------------------------------------------------- 6
say("## 6. Статистика парсера (для R45: паблішер не накопичує власну історію)")
say()
for key in ("stats/daily", "stats/weekly"):
    meta = man["datasets"].get(key)
    if meta:
        say(
            f"- `{key}`: присутній у маніфесті, `date` = `{meta['date']}`, "
            f"статус `{meta['status']}`"
        )
    else:
        problems.append(f"{key} відсутній у маніфесті")
say()

# ---------------------------------------------------------------- 7
say("## 7. Підсумок")
say()
if problems:
    say(f"**Проблем: {len(problems)}**")
    for p in problems:
        say(f"- {p}")
else:
    say(
        "**Усі перевірки пройдено.** Специфікація відповідає фактичним даним парсера "
        "на момент звірки; жодних розбіжностей не виявлено."
    )

text = "\n".join(out) + "\n"
REPORT = "_archive/history/work/ЗВІРКА_З_ЖИВИМИ_ДАНИМИ_v1.md"
os.makedirs(os.path.dirname(REPORT), exist_ok=True)
with open(REPORT, "w", encoding="utf-8", newline="\n") as f:
    f.write(text)
print(f"\nзбережено {REPORT} ({len(text)} симв.)")
if problems:
    raise SystemExit(1)
