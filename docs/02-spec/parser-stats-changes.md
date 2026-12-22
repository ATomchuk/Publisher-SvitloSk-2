# Зміни в Parser-SvitloSk-2 для статистичних дайджестів

> **Статус:** `implemented` · **Клас:** вимоги й перевірка змін Parser-SvitloSk-2 · **Оновлено:** 2026-12-22 · **Джерело:** [stats-digest-plan](stats-digest-plan.md) · **Перевірено на:** Parser `main` = [`6d59bbe`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/6d59bbe62781346c9b21b56cb33817d37ecbef18)

Цей документ фіксує зміни на стороні `Parser-SvitloSk-2`, потрібні модулю
паблішера `stats_digest`, і що саме з них уже реалізовано. Парсерну частину
закрито в [`4c84f41`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/4c84f41)
та [`6d59bbe`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/6d59bbe62781346c9b21b56cb33817d37ecbef18);
відкриті зауваження ревʼю `4c84f41` виправлено в `6d59bbe`. Документ
лишається нормативним записом вимог і перевірки.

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

## 2. Стан на 2026-12-22 (після `6d59bbe`)

| Що | Стан | Примітка |
|---|---|---|
| Інваріант `affected_houses <= total_houses` | ✅ виправлено в [`603e115`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/603e115); живий W51: `14 884 / 14 884` | 23 округи, суми збігаються |
| `stats/weekly.json` | ✅ у маніфесті, W51 `status: ok` | основа тижневого MVP |
| `archive/stats/weekly/YYYY-WNN.json` | ✅ W49–W51 у `manifest.datasets` із канонічним SHA-256 | `refresh_manifest` сканує `archive/stats/weekly/*.json` |
| `stats/monthly.json` | ✅ є `2026-11`; перший повний місяць — після завершення `2026-12` | див. примітку про перехідний артефакт нижче |
| `archive/stats/monthly/YYYY-MM.json` | ✅ `stats/monthly/2026-11` у маніфесті | `archive/stats/monthly/*.json` |
| `stats/daily`, `stats/weekly`, `stats/ops-weekly` | ✅ у маніфесті | формат наявних полів не змінено |
| `retention.stats_days`, `archive_days`, `subqueues_archive_days` | ✅ 35 діб; `stats_monthly_months`: 14 | див. §6 |

Актуальний стан можна перевірити командами:

```powershell
gh api repos/ATomchuk/Parser-SvitloSk-2/commits/main --jq .sha
gh api repos/ATomchuk/Parser-SvitloSk-2/contents/data/manifest.json?ref=data --jq .html_url
```

Станом на 22.12 15:02 у гілці `data` ще лежить `stats/monthly.json` за
`2026-11`, створений до `6d59bbe`: `1/30` діб, `recompute_frozen: true`. Це
перехідний артефакт: після оновлення парсера його треба прибрати/пересобрати,
щоб не минула перевірка на повноту. Для нового повного місяця `6d59bbe` уже
не заморожує частковий результат.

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

### 4.2. Структура `monthly.json`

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
  Інакше стовпчики графіка не складаються в місяць. Для кожного фрагмента:
  `from`, `to`, `covered_days`, `expected_days`, `coverage`,
  `combined_avg_daily_hours_per_affected_house` (середньодобові години на
  зачеплений будинок у межах фрагмента), `gpv_avg_daily_outage_hours`.
  Місяць може мати 6 фрагментів (наприклад, `2026-11`: 1 + 4 повні тижні +
  30.11; `2027-08`: 1 + 4 повні тижні + 30–31.08);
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
  `avg_hours_per_affected_house = total_house_hours / unique_houses_month`
  (у знаменнику — канонізовані зіставлені й `unmatched` будинки); для
  `combined` середня рахується за зіставленими будинками:
  `avg_hours_per_affected_house = matched_hours_sum / affected_houses_month`,
  а `avg_daily_hours_per_affected_house = avg_hours_per_affected_house /
  covered_days`. `total_house_hours` у `combined` включає також години
  `unmatched`/відкинутих ключів, тому `avg * affected` може не дорівнювати
  `total_house_hours`; гейт Publisher перевіряє узгодженість із допуском.
  Поле `avg_daily_hours_per_affected_house` є лише в `combined`; поля
  `avg_hours_per_day` немає. Не називати `total_house_hours / covered_days`
  «годинами на будинок» — це сумарні будинко-години на добу, а не середнє на
  будинок;
- `affected_houses_month` — **обʼєднання** будинків, зачеплених хоча б один
  день місяця, приведених до еталонної версії реєстру місяця, без
  `unmatched`;
- `total_house_hours` — сума добових обʼєднаних інтервалів
  (`ГПВ ∪ аварійні ∪ планові`) без подвійного підрахунку;
- `overlap_house_hours` — сума добових перетинів; `unmatched_event_houses` —
  обʼєднання незіставлених житлових будинків за місяць;
- `status` — `"ok"` за `covered_days > 0`; частковість видно з
  `covered_days == period.expected_days` і `missing_days`. Publisher не
  публікує автоматично частковий період: гейт вимагає повного покриття.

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
3. Місяць фіксується (`period.recompute_frozen: true`) лише коли він повний
   (`covered_days == expected_days`, без пошкоджених діб) або коли початок
   місяця вже старший за `effective_date − archive_days` (35 діб). Неповний
   місяць у межах вікна лишається `recompute_frozen: false` і перезбирається
   при появі відсутніх діб. Це виправлено в `6d59bbe`.
4. `_stats_ready` має вважати місяць неготовим, якщо для останнього
   завершеного місяця немає архіву або незаморожений архів відстає від
   наявних сирих діб. Для bootstrap не вимагати місяць, старіший за retention.
5. На 1-ше число `prune_retention` не має видаляти перший день місяця до
   побудови monthly. Навіть якщо порядок уже правильний, для повтору 2–3-го
   числа потрібен запас (див. §6).

## 5. Проблема 3 — SHA-256 і маніфест для архівів

### Було до `4c84f41`

`src/core/storage.py::refresh_manifest` обходить лише `SHOWCASE_DATASETS`
(`emergency/*`, `planned/*`, `gpv/*`, `stats/daily`, `stats/weekly`,
`stats/ops-weekly`, `subqueues/*`). Тому:

- `data/archive/stats/weekly/2026-W50.json` і `W51.json` доступні за прямим
  Raw-URL, але їх немає в `manifest.json`;
- паблішер не може перевірити SHA-256 попереднього тижня перед показом
  дельти;
- після появи `monthly` та сама проблема буде з попереднім місяцем.

### Реалізовано

Архіви додаються **безпосередньо в `manifest.datasets`** — без окремого
файлу-індексу. Це мінімум рухомих частин і використовує наявний
`build_manifest`. Фактичний маніфест 22.12 уже містить `stats/monthly`,
`stats/monthly/2026-11` і `stats/weekly/2026-W49…W51`; `sha256` збігається з
`canonical_sha256(payload)`.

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

Окремий `data/stats/index.json` не створювався: реалізовано прямі записи в
`manifest.datasets`, без додаткового файлу, схеми й індексу.

> Наслідок для паблішера: ключі `stats/weekly/<week>` і
> `stats/monthly/<month>` зʼявляться в `unknown_datasets` щоденного
> `SourceClient`; це нормально — `stats_digest` читає їх окремим
> `stats_source`, а щоденні набори не змінюються.

## 6. Проблема 4 — retention і 31-денний місяць

Фактичні значення `config.yaml` після `4c84f41`:

```yaml
retention:
  operational_days: 10
  archive_days: 35
  stats_days: 35
  stats_weekly_weeks: 12
  stats_monthly_months: 14
  subqueues_changes_days: 30
  subqueues_archive_days: 35
stats:
  weekly_recompute_weeks: 4
```

`prune_retention` видаляє сирі архіви `archive/{emergency,planned,gpv}` за
`archive_days=35`, архіви `archive/stats/*.json` — за `stats_days=35`,
історичні знімки `subqueues` — за `subqueues_archive_days=35`. Для
31-денного місяця це дає 4-денний запас. Додатково, поки
`archive/stats/monthly/YYYY-MM.json` не заморожено, захищаються сирі архіви й
телеметрія попереднього місяця, а `prune_subqueues_history` — знімки
попереднього місяця та базовий знімок `<= 1-го числа` (`6d59bbe`).

**Реалізовано:**

- місяць рахувати до `prune_retention` (у `_sync_stats_for_date`);
- `archive_days`, `stats_days`, `subqueues_archive_days` — **35 діб**;
- `retention.stats_monthly_months: 14` для `archive/stats/monthly/*.json`;
  парсер імені — `_parse_iso_month_stem`;
- `recompute_frozen: true` ставиться лише для повного місяця або після
  виходу початку місяця за 35-денне вікно; частковий місяць у межах вікна
  лишається перезбираним;
- `prune_retention` приймає `stats_monthly_months`; тест
  `test_monthly_rollover_freeze_ready_manifest_and_retention` перевіряє
  збереження 14-го місяця, видалення старішого й захист сирого дня.

## 7. Тести й Definition of Done для парсера

Парсерну частину реалізовано в `4c84f41`; зауваження ревʼю закрито в
`6d59bbe`. Ключові тести парсера:

- `test_analytics.py::test_monthly_stats_lengths_fragments_empty_and_dst` —
  28/29/30/31 день, 4–6 фрагментів, ДСТ;
- `test_analytics.py::test_monthly_stats_partial_and_alias_dedup` — часткові
  дані, канонізація `unique_houses_month`, `unmatched`;
- `test_analytics.py::test_monthly_weeks_fragment_coverage_partial_when_planned_missing`;
- `test_stats_guard.py::test_monthly_guard_clean_and_violations`;
- `test_analytics_rollover.py::test_monthly_rollover_freeze_ready_manifest_and_retention`;
- `test_manifest.py::test_refresh_manifest_includes_stats_archives_and_skips_corrupt`.

1. **Аналітика:** ✅ `build_monthly_stats` для 28, 29, 30 і 31 дня; ДСТ-місяці
   (23/25-годинна доба); порожній місяць; часткові дані (`missing_days`);
   унікальні будинки обʼєднуються за місяць; `sum(weeks[].covered_days) ==
   period.covered_days`; фрагменти не перетинаються й покривають місяць.
2. **Валідатор:** ✅ `validate_monthly_stats` ловить `affected_houses_month >
   total_registry_houses` (загалом і в окрузі), неправильні суми `by_okruh`,
   `pct` поза `[0,100]`, середні години понад 775/25, відʼємні лічильники;
   кейс W51 `14901 > 14884` лишається в `test_stats_guard.py`.
3. **Пайплайн/rollover:** ✅ на симульованій даті `2027-01-01` створюються
   `stats/monthly.json` і `archive/stats/monthly/2026-12.json`; `_stats_ready`
   не пропускає побудову; повний архів заморожується й не переписується;
   частковий у 35-денному вікні лишається `recompute_frozen: false`;
   `prune_retention` зберігає 14 місяців; `monthly` не зʼявляється до
   завершення першого повного місяця.
4. **Маніфест:** ✅ у `manifest.datasets` є `stats/monthly`,
   `stats/monthly/2026-12`, `stats/weekly/2026-W51`; `sha256` кожного
   архіву дорівнює `canonical_sha256(payload)`; після prune запис зникає.
5. **Схеми/доки:** ✅ `stats-monthly.schema.json` проходить
   `tools/validate_schemas.py`; оновлені `schemas/README.md`,
   `tools/term_lint.py`, `terminology/terms.yaml`, `docs/07-data-contracts.md`,
   `docs/14-terminology.md`, `docs/21-stats-specification.md`, `CHANGELOG.md`.
6. **Регресії:** ✅ живий W51 після змін: `14 884 / 14 884`,
   `affected_addresses_pct` 29.4/15.6; щоденний `stats/daily` і
   `stats/ops-weekly` не зламані; тести парсера охоплюють оновлені weekly й
   monthly.
7. **Після релізу парсера:** ✅ у паблішері знімок схем оновлено на
   `6d59bbe`: 7 схем, включно з `stats-weekly.schema.json` і
   `stats-monthly.schema.json`; `CONTRACT.lock.yml` фіксує `data_contract 1.1`.

## 8. Що НЕ входить у цю пропозицію

- зміна формул наявного `weekly` або `daily`, крім виправлення, уже
  зробленого в `603e115`;
- зміна `stats/ops-weekly` (операційна аналітика кронів для дайджестів не
  використовується);
- нові HTTP-запити до `hoe.com.ua` або зміна джерел;
- публікація в Telegram/Facebook — це задача паблішера `stats_digest`;
- зміна схеми `manifest.json` (наявного `additionalProperties` достатньо).

## 9. Короткий чекліст для PR у Parser-SvitloSk-2

- [x] Підтвердити, що `603e115` і живі далі тримають інваріант W51; не
  переробляти виправлення.
- [x] `build_monthly_stats` + тести для 28/29/30/31 дня, ДСТ, часткових даних.
- [x] `validate_monthly_stats` + тести порушень.
- [x] `finalize_monthly_stats`, `_sync_stats_for_date`, `_stats_ready`,
  `prune_retention`, `config.yaml`/`config.py` (+ retention 14 місяців і запас
  на 31-денний місяць).
- [x] `schemas/stats-monthly.schema.json` + реєстрація в схемах/термінах.
- [x] `refresh_manifest`: `stats/monthly` + архіви `stats/weekly/<week>` і
  `stats/monthly/<month>` із SHA-256.
- [x] Оновити `docs/21`, `docs/07`, `docs/14`, `schemas/README.md`,
  `CHANGELOG.md`; CI парсера зелений.
- [x] Повідомити власника Publisher про новий контракт/коміт для оновлення
  знімка `schemas/parser/`.

> **Стан на 2026-12-22 15:02:** повний `6d59bbe` уже на `main`; у гілці `data`
> ще лежить старий `stats/monthly.json` (`2026-11`, `1/30`,
> `recompute_frozen: true`), створений до виправлення. Його треба пересобрати
> або прибрати, щоб не залишати заморожений частковий місяць.
