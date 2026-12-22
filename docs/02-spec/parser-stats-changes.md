# Пропозиція змін до Parser-SvitloSk-2: статистика для дайджестів

> **Статус:** `decided` · **Клас:** передавання вимог до Parser-SvitloSk-2 · **Оновлено:** 2026-12-22 · **Джерело:** [stats-digest-plan](stats-digest-plan.md) · **Перевірено на:** Parser `main` = [`603e115`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/603e115)

Цей документ — самодостатній бриф для змін на стороні
`Parser-SvitloSk-2`, потрібних модулю паблішера `stats_digest`. Він описує:
що вже виправлено в парсері, які проблеми залишилися, у яких файлах і
функціях їх закривати та як перевірити результат.

## 1. Навіщо це парсеру

Паблішер готує **тижневий і місячний статистичні дайджести** для Telegram і
Facebook. Він не рахує статистику самостійно: джерело істини —
`stats` парсера. Для дайджестів потрібні:

1. коректні числові інваріанти (щоб не опублікувати неможливі числа);
2. місячна вітрина й архів за календарний місяць;
3. SHA-256 для архівів у маніфесті, щоб паблішер міг перевірити саме той
   архів, який порівнює з поточним періодом.

Це не змінює щоденні матеріали паблішера, не додає нових HTTP-запитів до
`hoe.com.ua` і не створює нового каналу доставки.

## 2. Поточний стан (перевірено 2026-12-22)

| Що | Стан | Дія |
|---|---|---|
| Інваріант `affected_houses <= total_houses` | ✅ **виправлено** в Parser [`603e115`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/603e115); живий W51 перезібрано 22.12 о 00:03:30: `14 884 / 14 884` | перевірити, не дублювати роботу |
| `stats/weekly.json` | ✅ є, у маніфесті, W51 `status: ok` | лишається основою тижневого MVP |
| `archive/stats/weekly/YYYY-WNN.json` | ✅ W50 і W51 доступні | додати до маніфесту із SHA-256 |
| `stats/monthly.json` | ❌ немає; у специфікації та коді відсутній | додати на етапі 1 |
| `archive/stats/monthly/YYYY-MM.json` | ❌ немає | додати на етапі 1 |
| `stats/daily`, `stats/weekly`, `stats/ops-weekly` | ✅ у маніфесті | не змінювати формат наявних полів |
| архіви `archive/stats/weekly/*` | ❌ не потрапляють у `manifest.datasets` | додати записи з SHA-256 |
| `retention.stats_days`, `archive_days`, `subqueues_archive_days` | 30 діб; `stats_weekly_weeks`: 12 | перевірити запас на 31-денний місяць (див. §6) |

Актуальний стан можна перевірити командами:

```powershell
gh api repos/ATomchuk/Parser-SvitloSk-2/contents/docs/21-stats-specification.md --jq .html_url
gh api repos/ATomchuk/Parser-SvitloSk-2/contents/data/stats/monthly.json --jq .html_url
```

Друга команда зараз повертає 404; перша — чинну специфікацію.

## 3. Проблема 1 — `affected_houses > total_houses` (уже виправлено)

### Що було

21.12 у живому W51 було:

- `combined.affected_houses_week = 14 901` при `total_registry_houses = 14 884`;
- м. Старокостянтинів — `6 284` при `6 277`;
- Великомацевицький округ — `285` при `276`;
- Волице-Керекешинський округ — `157` при `156`;
- `affected_addresses_pct` показував `100.0%` через примусове обрізання
  `min(100.0, ...)`.

Причина — історичні ключі будинків із різних версій реєстру `subqueues`
обʼєднувалися без приведення до однієї (еталонної) версії; один будинок міг
порахуватися двічі після перейменування або зміни ключа.

### Що зроблено в парсері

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

### Перевірка на 2026-12-22

Живий W51 після перезбирання має `14 884 / 14 884` зачеплених будинків,
`gpv.affected_houses_week = 14 884`, по округах `affected_houses == total_houses`
(наприклад, місто `6 277 / 6 277`). `emergency.affected_addresses_pct = 29.4`,
`planned.affected_addresses_pct = 15.6`.

**Що залишити в парсері:** регресійні тести з `tests/unit/test_stats_guard.py`
(випадок `14 901 > 14 884`) і `tests/unit/test_analytics.py`
(`test_weekly_registry_rename_via_alias_no_double_count`), а також
розповсюдити той самий валідаційний підхід на новий місячний зріз.

## 4. Проблема 2 — місячна аналітика

### Чому не можна порахувати місяць із тижневих архівів

- ISO-тижні не збігаються з календарними місяцями;
- `unique_houses_week` не можна сумувати: один будинок повторюється в різних
  тижнях;
- у 31-денному місяці добових архівів може бути недостатньо, якщо рахувати
  після прибирання.

Тому місяць будується з **сирих добових архівів** тим самим ядром, що й
тиждень, але з обʼєднанням унікальних будинків за весь місяць.

### 4.1. Артефакти, які має створювати парсер

- `data/stats/monthly.json` — вітрина останнього завершеного календарного
  місяця;
- `data/archive/stats/monthly/YYYY-MM.json` — архів цього місяця;
- `schemas/stats-monthly.schema.json` — нова JSON-схема (Draft 2020-12,
  `additionalProperties: false`).

### 4.2. Пропонована структура `monthly.json`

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
    "days_in_month": 31,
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
  `days_in_month` = 28/29/30/31; `covered_days` = кількість діб із даними;
- `weeks[]` — **4–5 календарних фрагментів місяця**, обрізаних по його межах
  (наприклад, 1–6, 7–13, 14–20, 21–27, 28–31 грудня), а не повні ISO-тижні.
  Інакше стовпчики графіка не складаються в місяць. Для кожного фрагмента:
  `from`, `to`, `covered_days`, `expected_days`, `coverage`,
  `combined_avg_daily_hours_per_affected_house` (середньодобові години на
  зачеплений будинок у межах фрагмента), `gpv_avg_daily_outage_hours`;
- `emergency` / `planned`: ті самі поля, що у weekly, але з суфіксом `_month`:
  `unique_houses_month`, `affected_addresses_pct`, `events_count`,
  `house_outage_occurrences`, `total_house_hours`,
  `avg_hours_per_affected_house`, `peak_day`, `top_settlements`, `days[]`,
  `coverage`, `telemetry_issues_count`;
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
- **важливо про середні:** `avg_hours_per_affected_house` =
  `total_house_hours / affected_houses_month` (за весь період);
  `avg_daily_hours_per_affected_house` =
  `avg_hours_per_affected_house / covered_days`. Не називати
  `total_house_hours / covered_days` «годинами на будинок» — це сумарні
  будинко-години на добу, а не середнє на будинок;
- `affected_houses_month` — **обʼєднання** будинків, зачеплених хоча б один
  день місяця, приведених до еталонної версії реєстру місяця;
- `total_house_hours` — сума добових обʼєднаних інтервалів
  (`ГПВ ∪ аварійні ∪ планові`) без подвійного підрахунку;
- `overlap_house_hours` — сума добових перетинів; `unmatched_event_houses` —
  обʼєднання незіставлених житлових будинків за місяць;
- `status` — `"ok"` за `covered_days > 0`; частковість видно з
  `covered_days == days_in_month` і `missing_days`.

### 4.3. Де саме змінювати код парсера

| Файл | Що зробити |
|---|---|
| `src/core/analytics.py` | додати `build_monthly_stats`; узагальнити `_build_weekly_*` до періодних функцій або додати monthly-аналоги. Використати `_collect_day_address_facts`, `_collect_day_gpv_facts`, `_build_weekly_registry_view` (перейменувати/узагальнити за потреби), `_format_okruh_rows`; **не викликати `build_weekly_stats` для місяця**. |
| `src/core/stats_guard.py` | додати `validate_monthly_stats`; узагальнити `_validate_common` прапорцем `is_monthly`; ліміт середніх годин для місяця — до `775` (31×25), а `avg_daily_hours_per_affected_house` — до `25`; перевіряти `affected_houses_month <= total_registry_houses` і суми `by_okruh`. |
| `src/core/stats_pipeline.py` | додати `finalize_monthly_stats` за зразком `finalize_weekly_stats`: читає сирі архіви й телеметрію через `_RunCache`, історичні реєстри через `load_subqueues_registry_for_day`; пише `archive/stats/monthly/YYYY-MM.json` і (для останнього завершеного місяця) `stats/monthly.json`; перевіряє `validate_monthly_stats`; додати `_last_completed_calendar_month(effective_date)` і виклик із `_sync_stats_for_date`; додати місяць у `_stats_ready`. |
| `src/core/rollover.py` | додати `_parse_iso_month_stem`; параметр `stats_monthly_months` у `prune_retention`; виклик із `run_rollover`; якщо `stats/monthly` буде в `SHOWCASE_DATASETS`, врахувати його в bootstrap/`_all_showcase_present` за потреби. |
| `src/core/storage.py` | додати `("stats/monthly", "stats", ("stats", "monthly.json"))` до `SHOWCASE_DATASETS`; оновити `refresh_manifest` для архівних записів (див. §5). |
| `src/core/config.py`, `config.yaml` | додати `retention.stats_monthly_months: 14` (можна 24) у `RetentionConfig` і парсер конфігу; перевірити вікно зберігання сирих архівів (§6). |
| `schemas/stats-monthly.schema.json` | нова схема; зареєструвати в `schemas/README.md`, `tools/validate_schemas.py`, `tests/unit/test_contracts.py`, `tools/term_lint.py` (де перевіряються coverage-переліки). |
| `terminology/terms.yaml`, `docs/07-data-contracts.md`, `docs/14-terminology.md`, `docs/21-stats-specification.md`, `CHANGELOG.md` | синхронно описати новий контракт і поля; за правилами парсера це обовʼязково для зміни схеми. |

### 4.4. Порядок виклику й заморожування

1. `run_rollover` уже виконує `_sync_stats_for_date` **до**
   `prune_retention`. Місячний розрахунок має вписуватися в цей самий виклик:
   на 1-ше число місяця сирі архіви за всі дні попереднього місяця ще на місці.
2. `_sync_stats_for_date` визначає останній завершений календарний місяць і
   викликає `finalize_monthly_stats` до `prune_retention`.
3. Після першої успішної побудови місяць фіксується:
   `period.recompute_frozen: true`, архів більше не перераховується. На
   відміну від останніх тижнів, місяць не можна перерахувати після прибирання
   сирих добових архівів.
4. `_stats_ready` має вважати місяць неготовим, якщо для останнього
   завершеного місяця немає архіву, коли сирі дані за цей місяць іще доступні.
   Для bootstrap не вимагати місяць, старіший за retention (інакше перший
   запуск після впровадження вічно перебудовував би статистику).
5. На 1-ше число `prune_retention` не має видаляти перший день місяця до
   побудови monthly. Навіть якщо порядок уже правильний, для повтору 2–3-го
   числа потрібен запас (див. §6).

## 5. Проблема 3 — SHA-256 і маніфест для архівів

### Поточний стан

`src/core/storage.py::refresh_manifest` обходить лише `SHOWCASE_DATASETS`
(`emergency/*`, `planned/*`, `gpv/*`, `stats/daily`, `stats/weekly`,
`stats/ops-weekly`, `subqueues/*`). Тому:

- `data/archive/stats/weekly/2026-W50.json` і `W51.json` доступні за прямим
  Raw-URL, але їх немає в `manifest.json`;
- паблішер не може перевірити SHA-256 попереднього тижня перед показом
  дельти;
- після появи `monthly` та сама проблема буде з попереднім місяцем.

### Пропозиція (рекомендовано)

Додавати архіви **безпосередньо в `manifest.datasets`** — без окремого
файлу-індексу. Це мінімум рухомих частин і використовує наявний
`build_manifest`.

1. У `src/core/storage.py::refresh_manifest` після циклу
   `SHOWCASE_DATASETS` додати сканування:
   - `data/archive/stats/weekly/*.json` → ключі
     `stats/weekly/<YYYY-WNN>`, наприклад `stats/weekly/2026-W51`;
   - `data/archive/stats/monthly/*.json` → ключі
     `stats/monthly/<YYYY-MM>`, наприклад `stats/monthly/2026-12`;
   - за бажанням `data/archive/stats/*.json` → ключі
     `stats/daily/<YYYY-MM-DD>` (для повноти; для дайджестів не обовʼязково).
2. Для кожного файлу передавати в `build_manifest` пару
   `(f"data/archive/stats/...", payload)`. `build_manifest` сам порахує
   `sha256 = canonical_sha256(payload)` — це **канонічний SHA-256 JSON**, а не
   хеш сирих байтів файлу; саме так уже працює `stats/weekly`.
3. Архівні payload уже містять потрібні `schema_version`, `generated_at`,
   `status`; для `monthly` ці поля мають бути обовʼязковими в схемі.
4. Перевірити, що `manifest.schema.json` не потребує змін: `datasets` уже
   має `additionalProperties`; додати тести на нові ключі й SHA.
5. `refresh_manifest` викликається після `prune_retention`, тому видалені
   архіви автоматично зникають із маніфесту, а нові зʼявляються.

Приклад очікуваних записів:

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

Альтернатива — окремий `data/stats/index.json` (масив `path`/`sha256`/`period`)
із записом `stats/index` у маніфесті. Вона теж прийнятна, але потребує ще
одного файлу, його власної схеми й перевірки. Для MVP рекомендовано прямі
записи в `manifest.datasets`.

> Наслідок для паблішера: ключі `stats/weekly/<week>` і
> `stats/monthly/<month>` зʼявляться в `unknown_datasets` щоденного
> `SourceClient`; це нормально — `stats_digest` читає їх окремим
> `stats_source`, а щоденні набори не змінюються.

## 6. Проблема 4 — retention і 31-денний місяць

Зараз `config.yaml`:

```yaml
retention:
  operational_days: 10
  archive_days: 30
  stats_days: 30
  stats_weekly_weeks: 12
  subqueues_changes_days: 30
  subqueues_archive_days: 30
stats:
  weekly_recompute_weeks: 4
```

`prune_retention` видаляє сирі архіви `archive/{emergency,planned,gpv}` за
`archive_days=30`, архіви `archive/stats/*.json` — за `stats_days=30`,
історичні знімки `subqueues` — за `subqueues_archive_days=30`. Для
31-денного місяця це межа без запасу: якщо побудова 1-го числа не вдалася,
2-го числа перший день уже прибраний.

**Мінімум для коректності:**

- місяць рахувати до `prune_retention` (у `_sync_stats_for_date`);
- після першої успішної побудови — `recompute_frozen: true` і не
  перераховувати.

**Рекомендовано для надійності:**

- збільшити `archive_days`, `stats_days`, `subqueues_archive_days` (і
  перевірити `operational_days` для телеметрії) до **35 діб** або додати
  окремий `monthly_grace_days` та не прибирати сирі дані, поки monthly за
  попередній місяць не записаний;
- додати `retention.stats_monthly_months: 14` (або 24) для
  `archive/stats/monthly/*.json`; парсер імені — `_parse_iso_month_stem`;
- `prune_retention` приймає новий параметр і має тест на збереження
  попереднього місяця та видалення старшого за 14 місяців.

## 7. Тести й Definition of Done для парсера

1. **Аналітика:** `build_monthly_stats` для 28, 29, 30 і 31 дня; ДСТ-місяці
   (23/25-годинна доба); порожній місяць; часткові дані (`missing_days`);
   унікальні будинки обʼєднуються за місяць, а не сумуються з тижнів;
   `sum(weeks[].covered_days) == period.covered_days`; фрагменти `weeks[]` не
   перетинаються й покривають місяць без пропусків.
2. **Валідатор:** `validate_monthly_stats` ловить `affected_houses_month >
   total_registry_houses` (загалом і в окрузі), неправильні суми `by_okruh`,
   `pct` поза `[0,100]`, середні години понад 775/25, відʼємні лічильники;
   кейс W51 `14901 > 14884` лишається в `test_stats_guard.py`.
3. **Пайплайн/rollover:** на симульованій даті `2027-01-01` (і для
   `2027-02-01`) створюються `stats/monthly.json` і
   `archive/stats/monthly/2026-12.json`; `_stats_ready` не пропускає
   побудову; архів заморожується й не переписується; `prune_retention`
   зберігає 14 місяців; `monthly` не зʼявляється до завершення першого
   повного місяця.
4. **Маніфест:** у `manifest.datasets` є `stats/monthly`,
   `stats/monthly/2026-12`, `stats/weekly/2026-W51`; `sha256` кожного
   архіву дорівнює `canonical_sha256(payload)`; після prune запис зникає.
5. **Схеми/доки:** `stats-monthly.schema.json` проходить
   `tools/validate_schemas.py`; оновлені `schemas/README.md`,
   `tools/term_lint.py`, `terminology/terms.yaml`, `docs/07-data-contracts.md`,
   `docs/14-terminology.md`, `docs/21-stats-specification.md`, `CHANGELOG.md`.
6. **Регресії:** `stats/weekly` для W51 після змін має ті самі валідні
   числа (`14 884 / 14 884`, `affected_addresses_pct` 29.4/15.6);
   щоденний `stats/daily` і `stats/ops-weekly` не зламані; `pytest`, `ruff`,
   `mypy` у CI парсера зелені.
7. **Після релізу парсера:** у паблішері оновити знімок схем
   (`schemas/parser/`, `CONTRACT.lock.yml`) через
   `tools/sync_parser_contract.py` і зафіксувати новий `data_contract`.

## 8. Що НЕ входить у цю пропозицію

- зміна формул наявного `weekly` або `daily`, крім виправлення, уже
  зробленого в `603e115`;
- зміна `stats/ops-weekly` (операційна аналітика кронів для дайджестів не
  використовується);
- нові HTTP-запити до `hoe.com.ua` або зміна джерел;
- публікація в Telegram/Facebook — це задача паблішера `stats_digest`;
- зміна схеми `manifest.json` (наявного `additionalProperties` достатньо).

## 9. Короткий чекліст для PR у Parser-SvitloSk-2

- [ ] Підтвердити, що `603e115` і живі далі тримають інваріант W51; не
  переробляти виправлення.
- [ ] `build_monthly_stats` + тести для 28/29/30/31 дня, ДСТ, часткових даних.
- [ ] `validate_monthly_stats` + тести порушень.
- [ ] `finalize_monthly_stats`, `_sync_stats_for_date`, `_stats_ready`,
  `prune_retention`, `config.yaml`/`config.py` (+ retention 14 місяців і запас
  на 31-денний місяць).
- [ ] `schemas/stats-monthly.schema.json` + реєстрація в схемах/термінах.
- [ ] `refresh_manifest`: `stats/monthly` + архіви `stats/weekly/<week>` і
  `stats/monthly/<month>` із SHA-256.
- [ ] Оновити `docs/21`, `docs/07`, `docs/14`, `schemas/README.md`,
  `CHANGELOG.md`; CI парсера зелений.
- [ ] Повідомити власника Publisher про новий контракт/коміт для оновлення
  знімка `schemas/parser/`.
