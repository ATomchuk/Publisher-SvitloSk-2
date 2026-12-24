# Зміни в Parser-SvitloSk-2 для статистичних дайджестів

> **Статус:** `implemented` · **Клас:** вимоги й перевірка змін Parser-SvitloSk-2 · **Оновлено:** 2026-12-24 · **Джерело:** [stats-digest-plan](stats-digest-plan.md) · **Перевірено на:** Parser [`cbe755a`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/cbe755a4cc20d81e12b993e10d35ee73bac0d3de) (`data_contract` 1.3) + знімок схем і `CONTRACT.lock.yml` у Publisher; попередні етапи — `cdf6ce9`, [`6d59bbe`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/6d59bbe62781346c9b21b56cb33817d37ecbef18), `4c84f41`, `603e115`

Цей документ фіксує зміни на стороні `Parser-SvitloSk-2`, потрібні модулю
паблішера `stats_digest`, і що саме з них реалізовано. Попередній етап
закрито в [`4c84f41`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/4c84f41)
та [`6d59bbe`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/6d59bbe62781346c9b21b56cb33817d37ecbef18);
повторний аудит 22–23.12 додав явний контракт готовності періоду
(`stats_readiness`), стабільні ревізії архівів, чернетковий місячний архів із
grace-періодом і ручний backfill `--month` — усе це закомічено в
[`cdf6ce9`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/cdf6ce99ec26a67722746fa0604677a27fc08181)
(23.12). Документ лишається нормативним записом вимог і перевірки.

## 1. Навіщо це парсеру

Паблішер готує **тижневий і місячний статистичні дайджести** для Telegram і
Facebook. Він не рахує статистику самостійно: джерело істини —
`stats` парсера. Для дайджестів потрібні:

1. **Явний контракт готовності періоду** — щоб Publisher не вгадував за
   `status`, чи період повний, а спирався на одну функцію парсера.
2. **Стабільні ревізії архівів** — щоб після публікації відрізняти справжню
   семантичну зміну даних від перезбирання з іншим `generated_at`.
3. **Життєвий цикл місяця** — чернетковий архів для неповного місяця,
   вітрина `stats/monthly.json` лише для повного замороженого місяця,
   `monthly_completion_grace_days` і захист сирих даних до deadline.
4. **SHA-256 архівів у маніфесті** — щоб паблішер перевірив саме той архів,
   який порівнює з поточним періодом.

Це не змінює щоденні матеріали паблішера, не додає нових HTTP-запитів до
`hoe.com.ua` і не створює нового каналу доставки.

## 2. Стан реалізації (2026-12-23)

| Що | Стан | Примітка |
|---|---|---|
| `src/core/stats_readiness.py` | ✅ `period_state`, `period_ready`; реекспорт із `stats_guard.py` | єдине джерело істини готовності періоду, §3 |
| `status` у `stats/weekly`, `stats/monthly` | ✅ будується через `period_state`: повний період — `ok`, частковий — `waiting` | §3 |
| `stats_guard.py` | ✅ перевіряє календарні `expected_days`, 4–6 фрагментів і суми `weeks[]`, узгодженість середніх і відсотків; частковий payload зі `status: waiting` валідний | §3, §4 |
| Ревізії тижневих архівів | ✅ старт 1; інкремент лише за семантичної зміни (без `generated_at`/`finalized_at`); заморожений архів не переписується | §4 |
| Місячні ревізії | ✅ те саме правило для draft/rebuild; заморожений місяць не переписується | §4, §5 |
| Місячний draft | ✅ неповний місяць — `archive/stats/monthly/YYYY-MM.json` зі `status: waiting`, `period.recompute_frozen: false` | §5 |
| `stats/monthly.json` | ✅ лише повний нефкорумпований (заморожений) місяць; чернетка без showcase | §5 |
| `monthly_completion_grace_days` | ✅ `retention.monthly_completion_grace_days`, типово `7` | §5 |
| Bootstrap-tail guard | ✅ після deadline новий частковий місячний архів не створюється | §5 |
| Захист сирих даних | ✅ архіви, телеметрія, знімки `subqueues` попереднього місяця захищаються за часом до deadline, навіть якщо draft-архіву немає | §5, §7 |
| `run_daily_rollover.py --month YYYY-MM` | ✅ ручний backfill: старіші місяці — лише архів; останній завершений — може оновити showcase | §5 |
| `status/stats.json` | ✅ `details.weekly_digest` і `details.monthly_digest` — точні ключі, обʼєкт завжди | §3 |
| Архіви в маніфесті | ✅ `stats/weekly/<YYYY-WNN>`, `stats/monthly/<YYYY-MM>` із канонічним SHA-256 | §6 |
| Retention | ✅ `stats_monthly_months: 14`; `archive_days`/`stats_days`/`subqueues_archive_days` — 35 діб | §7 |
| Схеми/доки парсера | ✅ `stats-monthly.schema.json`, `docs/21-stats-specification.md`, `CHANGELOG.md`, тести | §10 |
| Контракт Publisher | ✅ `schemas/parser/CONTRACT.lock.yml` і знімок схем оновлено на `cbe755a` (2026-12-24; 7 схем; `data_contract 1.3`: необовʼязкові `gpv.houses_by_subqueue` і `gpv.days[].hours_by_subqueue` для weekly та monthly) | §6 |

Актуальний стан можна перевірити командами:

```powershell
gh api repos/ATomchuk/Parser-SvitloSk-2/commits/main --jq .sha
gh api repos/ATomchuk/Parser-SvitloSk-2/contents/data/manifest.json?ref=data --jq .html_url
```

Станом на 22.12 15:02 у гілці `data` лежав старий `stats/monthly.json` за
`2026-11` (`1/30`, `recompute_frozen: true`), створений до `6d59bbe`. Після
оновлення парсера його треба пересобрати або прибрати: частковий місяць тепер
не заморожується завчасно, а `status/stats.json.details.monthly_digest.ready`
для нього буде `false`. Перший повний місячний випуск — за `2026-12` після
завершення місяця (орієнтир — 1.01.2027 у межах grace-періоду).

## 3. Контракт готовності періоду (`stats_readiness`)

### 3.1. Функції

```python
# src/core/stats_readiness.py
def period_state(kind: Literal["weekly", "monthly"], payload: Mapping[str, Any]) -> Literal["ok", "waiting"]
def period_ready(payload: Mapping[str, Any]) -> bool
```

Обидві функції реекспортуються з `src/core/stats_guard.py`, щоб виклики могли
йти через будь-який із модулів.

`period_state(kind, payload)` вирішує **лише за покриттям** і ніколи не кидає
винятку на частковому або пошкодженому payload (невідомий `kind` → `ValueError`):

- календарна кількість діб періоду: 7 для ISO-тижня; 28/29/30/31 для
  `YYYY-MM`;
- `status == "ok"` для періоду лише тоді, коли
  `period.covered_days == calendar_expected`,
  `period.expected_days == calendar_expected`,
  `period.missing_days == []` і `combined.data_available is True`;
- у будь-якому іншому разі — `"waiting"`. Частковий період ніколи не `ok`;
  повне покриття без `combined` (немає реєстру) — теж `waiting`, не `ready`.

`period_ready(payload)` визначає вид періоду з наявності `iso_week` або
`month` і повертає `True` лише за `payload["status"] == "ok"` **і**
`period_state(kind, payload) == "ok"`. Це готовність до публікації; Publisher
додатково проходить власний гейт якості.

### 3.2. Статус у вітринах і архівах

Побудовники аналітики (`build_weekly_stats`, `build_monthly_stats`)
встановлюють `status` через `period_state`: повний період — `"ok"`, будь-який
частковий — `"waiting"`. `status: "ok"` більше не означає «є хоч один день
даних»: він означає повне покриття. Частковий тиждень/місяць лишається
валідним payload зі `status: "waiting"` (схема це допускає), його можна
зберігати в архіві як чернетку, але Publisher його не публікує.

`stats_guard.validate_weekly_stats` / `validate_monthly_stats` додатково
перевіряють:

- календарну кількість діб і межі `period`;
- `status: ok` лише за повного покриття; частковий payload зі `status: waiting`
  проходить валідацію;
- для місяця — `weeks[]` із 4–6 суміжних фрагментів, суми `expected_days` /
  `covered_days` дорівнюють `period.expected_days` / `period.covered_days`;
- узгодженість середніх (`avg_hours_per_affected_house` з годинами й
  будинками, `avg_daily_hours_per_affected_house` з `covered_days`) і
  відсотків `affected_addresses_pct` у межах допуску, як у гейті Publisher.

Парсерні тести контракту: `tests/unit/test_stats_guard.py`,
`tests/unit/test_stats_readiness.py` (якщо винесено окремо),
`tests/unit/test_analytics.py`, `tests/unit/test_analytics_rollover.py`.

### 3.3. `status/stats.json.details`

`status/stats.json.details` містить **точні** ключі `weekly_digest` і
`monthly_digest` (без вкладеного `digest_readiness`). Кожне значення — обʼєкт
для очікуваного періоду (навіть якщо архіву немає):

```json
{
  "weekly_digest": {
    "period": "2026-W51",
    "covered_days": 7,
    "expected_days": 7,
    "ready": true,
    "frozen": true,
    "revision": 2
  },
  "monthly_digest": {
    "period": "2026-12",
    "covered_days": null,
    "expected_days": null,
    "ready": false,
    "frozen": null,
    "revision": null
  }
}
```

| Поле | Коли архів є | Коли архіву немає або він пошкоджений |
|---|---|---|
| `period` | `iso_week` / `month` архіву | очікуваний період (`YYYY-WNN` / `YYYY-MM`) |
| `covered_days`, `expected_days` | значення з `period` | `null` |
| `ready` | `period_ready(payload)` і `period == очікуваний` | `false` |
| `frozen` | `period.recompute_frozen is True` | `null` |
| `revision` | `revision` архіву | `null` |

## 4. Стабільні ревізії архівів

### 4.1. Тижневий архів

- `revision` починається з `1`.
- Перезбирання тижня **не** змінює архів і не збільшує `revision`, якщо
  семантичний payload не змінився; `generated_at`, `finalized_at` і саме поле
  `revision` при порівнянні ігноруються (канонічний JSON без цих полів).
- Якщо семантичний payload змінився — `revision` збільшується на 1, архів
  переписується.
- Заморожений тижневий архів (`period.recompute_frozen: true`) ніколи не
  переписується; showcase може синхронізуватися з нього. Тиждень заморожується,
  коли понеділок < `reference_date − archive_days`.

### 4.2. Місячний архів

Те саме правило: старт `1`, семантична зміна під час чернетки/перезбирання
збільшує `revision`; перезбирання лише з новими часовими мітками не переписує
архів і не змінює ревізію; заморожений місяць не переписується навіть із
новими сирими днями. **Перехід заморозки** (`recompute_frozen` `false → true`)
вважається семантичною зміною й також додає `+1` до ревізії.

### 4.3. Наслідок для Publisher

Ключ ідемпотентності — `kind` + `period`, а не хеш. `revision` і
`source_sha256` входять у запис публікації `digest-state.json`. Якщо після
публікації вони змінилися, Publisher **не редагує** опублікований пост:
записує зміну в `post_publish_changes` і надсилає один дедуплікований алерт.
Явний `--replace` створює новий пост зі збереженням попередніх id. Деталі —
[stats-digest-plan §6](stats-digest-plan.md#6-ідемпотентність-і-політика-після-публікації).

## 5. Місячний життєвий цикл

### 5.1. Чому не можна порахувати місяць із тижневих архівів

- ISO-тижні не збігаються з календарними місяцями;
- `unique_houses_week` не можна сумувати: один будинок повторюється в різних
  тижнях;
- у 31-денному місяці добових архівів може бути недостатньо, якщо рахувати
  після прибирання.

Тому місяць будується з **сирих добових архівів** тим самим ядром, що й
тиждень, але з обʼєднанням унікальних будинків за весь місяць.

### 5.2. Артефакти

- `data/stats/monthly.json` — **вітрина** останнього завершеного календарного
  місяця; пишеться лише коли `period_ready(payload)` істинне (повний
  нефкорумпований місяць, `status: "ok"`, `combined.data_available: true`);
- `data/archive/stats/monthly/YYYY-MM.json` — архів місяця; до завершення може
  бути чернеткою зі `status: waiting`, `period.recompute_frozen: false`;
- `schemas/stats-monthly.schema.json` — JSON-схема (Draft 2020-12,
  `additionalProperties: false`).

### 5.3. Стани місяця

| Стан | `period.recompute_frozen` | `status` | `stats/monthly.json` | Коли |
|---|---|---|---|---|
| Чернетка (draft) | `false` | `waiting` | немає | місяць неповний і deadline ще не настав; перезбирається, коли зʼявляються сирі дні |
| Повний | `true` | `ok` | є (для останнього завершеного місяця) | `covered_days == expected_days`, без пошкоджених діб |
| Заморожена чернетка | `true` | `waiting` | немає | deadline настав, а місяць досі неповний; більше не перезбирається |
| Відсутній | — | — | немає | deadline вже настав і місяць неповний — новий частковий архів не створюється (bootstrap-tail guard) |

**Deadline** (`monthly_completion_deadline`) = перше число наступного місяця +
`retention.monthly_completion_grace_days` (типово `7`). Наприклад, для
`2026-12` deadline = `2027-01-08`.

- До deadline неповний місяць лишається чернеткою: `_stats_ready` приймає
  draft-архів без showcase і повертає `false`, коли сирих діб стало більше за
  `covered_days`, щоб перезбудувати архів.
- На deadline і пізніше неповний місяць заморожується (`recompute_frozen:
  true`, `status: waiting`), showcase не пишеться.
- Після deadline для місяця без архіву неповний архів не створюється
  (bootstrap-tail guard) — інакше «хвіст» bootstrap назавжди лишався б у
  маніфесті.
- Заморожений місяць більше не переписується; showcase синхронізується з
  нього лише якщо місяць повний.

### 5.4. Ручний backfill `--month YYYY-MM`

`src/runners/run_daily_rollover.py --month YYYY-MM [--date YYYY-MM-DD]`
(через `backfill_monthly_stats`) перебудовує конкретний місяць вручну:

- для **старіших** за останній завершений місяців — лише архів
  (`archive/stats/monthly/YYYY-MM.json`), showcase не чіпається;
- для **останнього завершеного** місяця — архів і showcase, коли місяць
  готовий (`period_ready`);
- заморожений архів — no-op (не переписується);
- неповний, майбутній або невалідний місяць → код виходу `2`; помилка
  гейту/пошкоджені дані → код `1`; після backfill маніфест оновлюється.

Backfill не обходить guard-и: неповний місяць усе одно лишиться чернеткою
(або замороженою чернеткою після deadline), а повний — заморозиться.

### 5.5. Порядок обчислень

1. `run_rollover` виконує `_sync_stats_for_date` **до** `prune_retention`.
2. `_sync_stats_for_date` визначає останній завершений календарний місяць і
   викликає `finalize_monthly_stats` до прибирання.
3. Місяць рахується з сирих архівів, телеметрії та історичних реєстрів через
   `_RunCache`.
4. `prune_retention` прибирає сирі дані лише після того, як місячний архів
   заморожено (або deadline минув — див. §7).

## 6. Маніфест і SHA-256 архівів

Архіви додаються **безпосередньо в `manifest.datasets`** — без окремого
файлу-індексу (`refresh_manifest` у `src/core/storage.py`):

- `data/archive/stats/weekly/*.json` → ключі `stats/weekly/<YYYY-WNN>`;
- `data/archive/stats/monthly/*.json` → ключі `stats/monthly/<YYYY-MM>`;
- `sha256` — **канонічний SHA-256 JSON** (`canonical_sha256(payload)`), а не
  хеш сирих байтів файлу.

Приклад записів:

```json
{
  "datasets": {
    "stats/monthly": {
      "path": "data/stats/monthly.json",
      "schema_version": "1.0",
      "sha256": "…",
      "generated_at": "2027-01-01T00:03:30+02:00",
      "date": null,
      "status": "ok"
    },
    "stats/monthly/2026-12": {
      "path": "data/archive/stats/monthly/2026-12.json",
      "schema_version": "1.0",
      "sha256": "…",
      "generated_at": "2027-01-01T00:03:30+02:00",
      "date": null,
      "status": "ok"
    },
    "stats/weekly/2026-W51": {
      "path": "data/archive/stats/weekly/2026-W51.json",
      "schema_version": "1.0",
      "sha256": "…",
      "generated_at": "2026-12-22T00:03:30+02:00",
      "date": null,
      "status": "ok"
    }
  }
}
```

`refresh_manifest` викликається після `prune_retention`, тому видалені архіви
зникають із маніфесту, а нові зʼявляються.

> Наслідок для паблішера: ключі `stats/weekly/<week>` і
> `stats/monthly/<month>` зʼявляються в `unknown_datasets` щоденного
> `SourceClient`; це нормально — `stats_digest` читає їх окремим
> `stats_source`, а щоденні набори не змінюються. Після коміту парсера
> `cdf6ce9` lead оновив `schemas/parser/CONTRACT.lock.yml` і знімок схем
> (2026-12-23).

## 7. Retention сирих даних і захист до deadline

Фактичні значення `config.yaml`:

```yaml
retention:
  operational_days: 10
  archive_days: 35
  stats_days: 35
  stats_weekly_weeks: 12
  stats_monthly_months: 14
  monthly_completion_grace_days: 7
  subqueues_changes_days: 30
  subqueues_archive_days: 35
stats:
  weekly_recompute_weeks: 4
```

- `prune_retention` видаляє сирі архіви `archive/{emergency,planned,gpv}` за
  `archive_days=35`, архіви `archive/stats/*.json` — за `stats_days=35`,
  історичні знімки `subqueues` — за `subqueues_archive_days=35`, місячні
  архіви — за `stats_monthly_months=14`.
- **Захист до deadline:** сирі архіви, телеметрія та знімки `subqueues`
  (включно з базовим знімком `<= 1-го числа`) попереднього місяця захищаються
  за часом до `monthly_completion_deadline` — незалежно від того, чи draft-архів
  уже існує; додатково вони захищені, поки наявний місячний архів ще не
  заморожено. Це дає змогу дозібрати місяць, навіть якщо draft не створився.
- Для 31-денного місяця 35-денне вікно дає запас; захист до deadline діє
  понад нього.
- Місяць рахується **до** `prune_retention` (у `_sync_stats_for_date`).

## 8. Проблема `affected_houses > total_houses` (історичне виправлення)

21.12 у живому W51 було: `combined.affected_houses_week = 14 901` при
`total_registry_houses = 14 884`; м. Старокостянтинів — `6 284` при `6 277`,
Великомацевицький округ — `285` при `276`, Волице-Керекешинський — `157` при
`156`; `affected_addresses_pct` маскував це через `min(100.0, ...)`. Причина —
історичні ключі будинків із різних версій реєстру `subqueues` обʼєднувалися
без приведення до однієї (еталонної) версії.

У [`603e115`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/603e115):

- тижневі `combined`, `gpv` і відсотки `emergency`/`planned` приводяться до
  **останньої (еталонної) версії реєстру тижня** через прямі ключі й `aliases`
  (`_WeeklyRegistryView`, `_map_registry_keys`, `_build_weekly_registry_view`
  у `src/core/analytics.py`);
- ключі, яких немає в еталонній версії, не входять у лічильники будинків і
  округів, але їхні години лишаються в `total_house_hours`;
- прибрано маскувальні `min(100.0, ...)` і `min(24.0, ...)`;
- додано `src/core/stats_guard.py`: `validate_weekly_stats` і
  `validate_daily_stats` перевіряють `affected <= total`, суми `by_okruh`,
  `pct` у `[0, 100]`, межі годин і невідʼємність;
- при порушенні гейту зріз не записується, а `data/status/stats.json`
  отримує `status: "error"` і `details.gate_violations`.

Живий W51 після перезбирання: `14 884 / 14 884`, `gpv.affected_houses_week =
14 884`, по округах `affected_houses == total_houses`, `emergency.pct = 29.4`,
`planned.pct = 15.6`. Регресійні тести — `tests/unit/test_stats_guard.py` і
`tests/unit/test_analytics.py`
(`test_weekly_registry_rename_via_alias_no_double_count`). Той самий підхід
поширено на місячний зріз (`validate_monthly_stats`).

## 9. Місячна аналітика: структура і поля

Структура секцій повторює weekly, але з місячними назвами полів:

```json
{
  "schema_version": "1.0",
  "community_id": "UA68040390000011141",
  "month": "2026-12",
  "period": {
    "from": "2026-12-01",
    "to": "2026-12-31",
    "covered_days": 31,
    "expected_days": 31,
    "missing_days": [],
    "recompute_frozen": true
  },
  "generated_at": "...",
  "finalized_at": "...",
  "revision": 1,
  "status": "ok",
  "weeks": [
    {
      "from": "2026-12-01",
      "to": "2026-12-06",
      "covered_days": 6,
      "expected_days": 6,
      "coverage": "complete",
      "combined_avg_daily_hours_per_affected_house": 7.5,
      "gpv_avg_daily_outage_hours": 7.2
    }
  ],
  "emergency": {},
  "planned": {},
  "gpv": {},
  "combined": {}
}
```

Вимоги до полів:

- `month` — `YYYY-MM`; `period.from` — перше число, `period.to` — останнє;
  `period.expected_days` = 28/29/30/31; окремого `days_in_month` у `period`
  немає; `covered_days` = кількість діб із даними;
- `weeks[]` — **4–6 календарних фрагментів місяця**, обрізаних по його межах
  (наприклад, 1–6, 7–13, 14–20, 21–27, 28–31 грудня), а не повні ISO-тижні.
  Для кожного фрагмента: `from`, `to`, `covered_days`, `expected_days`,
  `coverage`, `combined_avg_daily_hours_per_affected_house`,
  `gpv_avg_daily_outage_hours`. Місяць може мати 6 фрагментів (`2026-11`:
  1 + 4 повні тижні + 30.11; `2027-08`: 1 + 4 повні тижні + 30–31.08);
- `emergency` / `planned`: ті самі поля, що у weekly, але з суфіксом `_month`:
  `unique_houses_month`, `affected_addresses_pct`, `events_count`,
  `house_outage_occurrences`, `total_house_hours`,
  `avg_hours_per_affected_house`, `peak_day`, `top_settlements`, `days[]`,
  `coverage`, `telemetry_issues_count`. `unique_houses_month` включає
  зіставлені з реєстром будинки, приведені до еталонної версії місяця, і
  зберігає незіставлені (`unmatched`) житлові будинки; тому він може бути
  більшим за `total_registry_houses` і не є чисельником
  `affected_addresses_pct`;
- `gpv`: `data_available`, `coverage`, `duration_semantics`,
  `covered_days`, `avg_daily_outage_hours`, `total_hours_by_subqueue`
  (сума по днях місяця), `days[]`, `affected_houses_month`,
  `total_house_hours`, `avg_hours_per_affected_house`,
  `registry_reference_version`, `telemetry_issues_count`;
- `combined`: `data_available`, `coverage`, `total_registry_houses`,
  `affected_houses_month`, `affected_addresses_pct`, `total_house_hours`,
  `avg_hours_per_affected_house`, `avg_daily_hours_per_affected_house`,
  `overlap_house_hours`, `unmatched_event_houses`,
  `registry_reference_version`, `by_okruh`, `unmatched_by_street`;
- **важливо про середні:** для `emergency`/`planned`
  `avg_hours_per_affected_house = total_house_hours / unique_houses_month`;
  для `combined` — `avg_hours_per_affected_house = matched_hours_sum /
  affected_houses_month`, а `avg_daily_hours_per_affected_house =
  avg_hours_per_affected_house / covered_days`. `total_house_hours` у
  `combined` включає також години `unmatched`/відкинутих ключів, тому
  `avg * affected` може не дорівнювати `total_house_hours`; гейт Publisher
  перевіряє узгодженість із допуском. Поля `avg_hours_per_day` немає;
- `affected_houses_month` — **обʼєднання** будинків, зачеплених хоча б один
  день місяця, приведених до еталонної версії реєстру місяця, без
  `unmatched`;
- `total_house_hours` — сума добових обʼєднаних інтервалів
  (`ГПВ ∪ аварійні ∪ планові`) без подвійного підрахунку;
- `overlap_house_hours` — сума добових перетинів; `unmatched_event_houses` —
  обʼєднання незіставлених житлових будинків за місяць;
- `status` — **`ok` лише за повного покриття** (`period_state`), інакше
  `waiting` (див. §3).

## 10. Тести й Definition of Done для парсера

Парсерні тести (у репозиторії Parser-SvitloSk-2, не в Publisher):

- `tests/unit/test_stats_readiness.py` (6 тестів) — `period_state` і
  `period_ready`: повний тиждень/місяць → `ok`/`True`; частковий → `waiting`/
  `False`; `status: ok` із неповним покриттям → не `ready`; `waiting` із
  повним покриттям → не `ready`; відсутній `combined.data_available`; повне
  покриття без `combined` → `waiting`; реекспорт із `stats_guard`;
- `tests/unit/test_analytics_rollover.py::test_weekly_archive_revision_semantic_changes_and_frozen_immutability`
  — ревізія тижня: семантична зміна → +1; нові часові мітки → без переписування
  й без зміни ревізії; заморожений архів не переписується;
- `tests/unit/test_analytics_rollover.py::test_monthly_draft_revision_semantic_changes_and_frozen_immutability`
  — те саме для місячного draft/rebuild і замороженого місяця;
- `tests/unit/test_analytics_rollover.py::test_monthly_draft_grace_bootstrap_tail_and_time_based_protection`
  — draft без showcase, `_stats_ready` перезбирає чернетку, grace deadline,
  заморожена чернетка, bootstrap-tail guard, захист сирих даних до deadline;
- `tests/unit/test_analytics_rollover.py::test_manual_month_backfill_cli_archive_only_and_latest_showcase`
  — `--month YYYY-MM`: старіші місяці лише архів, останній завершений може
  оновити showcase;
- `tests/unit/test_analytics_rollover.py::test_status_digest_readiness_absent_archives_are_null_objects`
  і `test_status_digest_readiness_full_month_showcase_and_revision` —
  `status/stats.json.details.weekly_digest`/`monthly_digest`: відсутній архів →
  обʼєкт із `null`, наявний → фактичні поля;
- `tests/unit/test_analytics.py::test_monthly_stats_lengths_fragments_empty_and_dst`
  — 28/29/30/31 день, 4–6 фрагментів, ДСТ;
- `tests/unit/test_analytics.py::test_monthly_stats_partial_and_alias_dedup` —
  часткові дані, канонізація `unique_houses_month`, `unmatched`;
- `tests/unit/test_analytics.py::test_monthly_weeks_fragment_coverage_partial_when_planned_missing`;
- `tests/unit/test_stats_guard.py::test_monthly_guard_clean_and_violations`,
  `test_guard_accepts_full_weekly_and_monthly_with_consistency`,
  `test_guard_weekly_status_calendar_and_combined_rules`,
  `test_guard_weekly_average_and_percentage_consistency`,
  `test_guard_monthly_fragments_and_coverage_rules` — паритет перевірок
  покриття, статусу, календаря, середніх і відсотків;
- `tests/unit/test_analytics_rollover.py::test_monthly_rollover_freeze_ready_manifest_and_retention`
  — оновлений тест повного місячного rollover: showcase, `_stats_ready`,
  маніфест і retention 14 місяців;
- `tests/unit/test_manifest.py::test_refresh_manifest_includes_stats_archives_and_skips_corrupt`.

Коміт парсера — [`cdf6ce9`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/cdf6ce99ec26a67722746fa0604677a27fc08181)
(23.12, на основі `ccf7999`/`6d59bbe`); `CONTRACT.lock.yml` і знімок схем
оновлено lead на `cdf6ce9`. Верифікація parser-core (2026-12-23, робоче
дерево): повний набір **305 passed** (22.40 s), `ruff check` і
`ruff format --check` чисті, `mypy` (98 файлів) чистий, `validate_schemas` і
`term_lint` парсера — pass.

## 11. Що НЕ входить

- зміна формул наявного `weekly` або `daily`, крім виправлення `603e115`;
- зміна `stats/ops-weekly` (для дайджестів не використовується);
- нові HTTP-запити до `hoe.com.ua` або зміна джерел;
- публікація в Telegram/Facebook — це задача паблішера `stats_digest`;
- зміна схеми `manifest.json` (наявного `additionalProperties` достатньо).

## 12. Короткий чекліст для PR у Parser-SvitloSk-2

- [x] Підтвердити, що `603e115` і живі далі тримають інваріант W51.
- [x] `build_monthly_stats` + тести для 28/29/30/31 дня, ДСТ, часткових даних;
  `validate_monthly_stats` + тести порушень.
- [x] `stats_readiness.period_state`/`period_ready`, реекспорт із
  `stats_guard.py`; `status` вітрин будується через `period_state`.
- [x] Стабільні ревізії weekly/monthly (семантична зміна → +1; часові мітки
  ігноруються; заморожений архів не переписується).
- [x] Місячний draft (`recompute_frozen: false`, `waiting`), showcase лише для
  повного замороженого місяця, `_stats_ready` приймає draft.
- [x] `retention.monthly_completion_grace_days` (типово 7), deadline,
  заморожена чернетка, bootstrap-tail guard, захист сирих даних до deadline,
  `--month YYYY-MM` backfill.
- [x] `status/stats.json.details.weekly_digest`/`monthly_digest` із точними
  полями; `CONTRACT.lock.yml` і знімок схем оновлено на `cdf6ce9` (lead,
  2026-12-23).
- [x] `refresh_manifest`: `stats/monthly` + архіви `stats/weekly/<week>` і
  `stats/monthly/<month>` із SHA-256.
- [x] `data_contract 1.3` (`cbe755a`, 2026-12-24): необовʼязкові
  `gpv.houses_by_subqueue` (12 підчерг, мультипідчергові будинки →
  `sum >= total_registry_houses`) і `gpv.days[].hours_by_subqueue`
  (0..24 год, сума по днях = `total_hours_by_subqueue`) симетрично для
  `stats-weekly` і `stats-monthly`; у Publisher читаються виключно через
  `.get(...)` для сумісності із замороженими старими архівами.
- [x] Оновити `docs/21`, `docs/07`, `docs/14`, `schemas/README.md`,
  `CHANGELOG.md`; CI парсера зелений.
