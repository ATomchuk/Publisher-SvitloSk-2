# Історія змін

> **Статус:** `implemented` · **Оновлено:** 2027-01-02
> **Не є нормативним.** Актуальні вимоги — [реєстр вимог](../_data/requirements.yml),
> [специфікації](../02-spec/) і [рішення](../05-decisions/README.md).

Історія змін документації, дизайну й коду паблішера. Записи новіші — зверху.
Цей файл замінює кореневий `CHANGELOG.md`: блок «стан готовності пакета» не
перенесено, бо він суперечив коду на момент перенесення.

---

## 2027-01-02 — місячний дайджест у форматі 4-карткової серії та каруселі

- **Публікація `2026-12` (2027-01-01):** після вирівнювання перевірки
  `combined.avg_hours_per_affected_house` (відносно `sum(by_okruh)`) і дозволу
  `weeks[].coverage == "partial"` за повного покриття діб (`3fa5153`) перший
  місячний дайджест `2026-12` успішно опубліковано в старому однопостовому
  форматі (Telegram `2478`, Facebook `1358327224024741_122137898229479201`).
- **4-картковий формат (2027-01-02):** місячний дайджест переведено на єдиний із
  тижневим формат — 4 темні безрамкові картки `THEME_DARK_TG` у Telegram (з
  автоматичним `gpv_followup` при переповненні 1024 символів) і 4 квадратні
  світлі картки 1440×1440 `THEME_LIGHT_FB` в одній каруселі Facebook.
  - **Тексти:** додано `stats_digest.{telegram,facebook,card}.monthly_series` і
    `stats_digest.card.facebook_monthly` у `messages/uk.yml` (без голої
    абревіатури «ГПВ»).
  - **Матеріали й графіка:** `monthly_gpv_week_matrix()` у
    `stats_digest_materials.py`, `build_monthly_telegram_posts()`,
    `build_facebook_monthly_text()`, узагальнені рендерери `render_monthly_*`
    (`stats_digest.py`) і `render_facebook_monthly_*`
    (`stats_digest_facebook.py`). Картка 2 (`gpv`) — теплова карта **12 підчерг ×
    4–6 тижневих фрагментів** (`год/добу`) + колонка «Місяць» зі шкалою
    `expected_days × 24 год`.
  - **Раннер і сумісність:** `_build_materials()` у `stats_digest_runner.py`
    формує серію/карусель для `weekly` і `monthly`; вже опублікований
    однопостовий `2026-12` лишається `already_published`. Новий формат
    увімкнеться з `2027-01` (`2027-02-01 09:30`).
- **Перевірки й документи:** прев'ю всіх 8 карток перевірено на реальному
  `2026-12.json` (**0 накладань тексту**); оновлено
  [stats-digest-plan](../02-spec/stats-digest-plan.md),
  [state](../02-spec/state.md), [runbook](../03-operations/runbook.md),
  [requirements.yml](../_data/requirements.yml) (`REQ-STATS-006`),
  [roadmap](../00-roadmap.md), [README](../README.md).

---

## 2027-01-01 — автопости про масові зміни підчерг (`subqueue-changes`)

- **Контракт і джерело:** додано `schemas/subqueue-changes.schema.json` до
  `VENDORED` (лок на `9dc8e5dd707d`, 9 схем) і модуль
  `src/publisher/subqueue_changes_source.py` (`REQ-SRC-009`) із fail-closed
  перевіркою маніфесту, шляху, схеми, статусу й канонічного SHA-256.
- **Публікація і стан:** додано `schemas/SUBQUEUE_CHANGES_STATE_v1.schema.json`,
  `subqueue_changes_state.py`, `subqueue_changes_materials.py`,
  `subqueue_changes_apply.py`, `subqueue_changes_runner.py`, текстові шаблони у
  `messages/uk.yml`, CLI `subqueue-changes` і воркфлоу
  `.github/workflows/subqueue-changes.yml` (`REQ-OPS-011`). Пости текстові в
  обох каналах, часткові перенесення містять вулиці з `items[]`, дедуплікація
  йде за канонічним ключем `(reference_version, settlement_id, old, new)`,
  bootstrap cutoff `2027-01-01` пропускає грудневі хвилі 2026 року.
- **Специфікація й тести:** [subqueue-changes](../02-spec/subqueue-changes.md),
  `tests/test_subqueue_changes.py`, `tests/test_workflows.py`.

---

## 2026-12-31 — ознака частковості вулиць (`partial`, `total_houses`) у каналі дисплея

- **Контракт і схема:** `schemas/parser/subqueue-tree.schema.json` додано до
  `VENDORED` у `tools/sync_parser_contract.py` (лок на `a8a2774a917e`, 8 схем).
  У `$defs.streetItem` схеми `schemas/DISPLAY_OUTAGES_v1.schema.json` додано
  адитивні поля `partial: boolean | null` і `total_houses: integer | null`.
- **Збагачення з мʼякою деградацією:** `SourceClient.load_subqueue_tree()`
  опційно читає `subqueues/tree` (шлях, схема, статус `ok`, канонічний
  SHA-256), не додаючи його до `USED_KEYS`. `parse_subqueue_tree()` індексує
  житлові будинки за `settlement_id` і назвою/`aliases` вулиці.
  `display_feed.py` виставляє `partial: false` (`reg_houses <= houses`),
  `partial: true` (непорожній піднабір) або `partial: null` (порожні будинки,
  `unverified_street`/`ambiguous_range`, відсутність у реєстрі чи недоступність
  `subqueues/tree`). За збою `subqueues/tree` жоден канал не заморожується.
- **Документація й тести:** оновлено [display-channel](../02-spec/display-channel.md),
  [source-contract](../02-spec/source-contract.md),
  [requirements.yml](../_data/requirements.yml) (`REQ-FEED-009`), додано тести
  у `tests/test_display_feed.py` і `tests/test_source.py`.

---

## 2026-12-30 — канал дисплея (display 1.0) та обмеження `day_log` лише зрізами `today`

- **`day_log` (коміт `ae9a769`, очищення стану `03c2963`):** після зсуву колонок
  в `/shutdown/eventlist` першоджерела `merge_day_log()` обмежено лише
  перевіреними зрізами `today` (`SLICES = ("today",)`), щоб прогнозні зрізи
  `tomorrow` не забруднювали журнал наступної доби до її початку; у
  `state.json["day_log"]` на гілці `state` видалено 13 пошкоджених записів за
  `2026-12-30` (збережено 8 валідних `09:00→17:00`) і всі 17 записів за
  `2026-12-31`. Оновлено [day-journal](../01-product/day-journal.md) та
  [ADR-0003](../05-decisions/ADR-0003-cumulative-day-journal.md).
- **Канал дисплея (коміт `b5a4db0`):** додано четвертий вихід паблішера —
  `data/display/today.json` і `data/display/tomorrow.json` у форматі
  `display` 1.0 для `3strichkiDisplej` v0.5 (`schemas/DISPLAY_OUTAGES_v1.schema.json`,
  `src/publisher/display_feed.py`, інтеграція в `src/publisher/runner.py` та
  `.github/workflows/publisher.yml`, тести `tests/test_display_feed.py`).
  Лише `active`/`upcoming` аварійні та планові події без номерів будинків і без
  обмеження 12:00 для `tomorrow.json`; канал працює поруч із `daily.json` +
  `meta.json` і `feed_watchdog.py` без змін. Зареєстровано `REQ-FEED-009` і
  нормалізовано [display-channel](../02-spec/display-channel.md),
  [data-feed](../02-spec/data-feed.md), [channels](../01-product/channels.md),
  [vision](../01-product/vision.md), [material-keys](../02-spec/material-keys.md),
  [runbook](../03-operations/runbook.md),
  [modes-and-flags](../03-operations/modes-and-flags.md) і
  [configuration](../04-reference/configuration.md).

---

## 2026-12-26 — write-ahead intent перед створенням поста (п. 4)

- **Схема:** `publications[].in_flight` — необовʼязкове адитивне поле
  `DIGEST_STATE_v1` (`channel`, `slot`, `started_at`, `run_id`, `revision`,
  `source_sha256`; `additionalProperties: false`). Старі журнали й W51 без
  поля валідні; `schema_version` лишився `1`.
- **Порядок створення:** intent атомарно пишеться перед кожним видимим
  `sendPhoto`/`sendMessage` Telegram (включно з `gpv_followup`) і перед
  Facebook `create_post` після завантаження неопублікованих фото. Якщо intent
  не записався — канал не викликається, елемент `failed`, поста немає. Після
  відповіді оновлюються слот/канал, intent очищається і все зберігається одним
  атомарним записом. Якщо запис результату не вдався після успішного поста,
  intent лишається на диску й у памʼяті; серія/канал зупиняється.
- **Відновлення:** `recover_in_flight_intent()` викликається в runner до
  bootstrap/вікна/fetch/гейту (для невирішених intent) і в `apply_digest()` до
  `same_source`/`replace`/`pending`. Підтверджена ціль очищає intent і
  нормалізує статуси; непідтверджена стає `unknown_outcome` (для серії — лише
  `telegram.posts[slot]`, попередні підтверджені слоти не змінюються), intent
  очищається, статуси перераховуються, `unknown_outcome`-алерт
  надсилається/дедуплікується, журнал зберігається один раз, канали не
  викликаються. `--dry-run` показує `unknown_outcome`/`would_send` і нічого не
  пише/не алертить. Старі журнали без `in_flight` працюють без змін.
- **Залишковий ризик GitHub Actions:** workflow комітить стан наприкінці прогону
  (`if: always()`); якщо runner зникне до commit/push, intent на ефемерному
  диску втратиться. Повний zero-gap потребує per-call push у `state` або
  зовнішнього durable store — окреме архітектурне рішення, не в цьому PR.
  Зафіксовано в [state](../02-spec/state.md),
  [stats-digest-plan](../02-spec/stats-digest-plan.md),
  [runbook](../03-operations/runbook.md) і [recovery](../03-operations/recovery.md).
- **Тести:** додано schema/roundtrip і invalid-intent тести; fake-клієнт бачить
  intent під час `sendPhoto`/`sendMessage`/`create_post` (uploads — без intent);
  успіх атомарно очищає intent; збій запису результату після успішного поста й
  падіння процесу після API-відповіді лишають intent, наступні два запуски не
  викликають канал; recovery на `gpv_followup` маркує лише слот; Facebook
  upload-помилка не створює intent, intent-write failure не викликає
  `create_post`; dry-run не змінює журнал; runner відновлює intent до
  вікна/fetch. `test_digest_state.py`, `test_stats_digest_apply.py`,
  `test_stats_digest_runner.py` — **175 passed**; ruff/format зелені.
- **Документація:** [state](../02-spec/state.md),
  [stats-digest-plan](../02-spec/stats-digest-plan.md),
  [runbook](../03-operations/runbook.md),
  [recovery](../03-operations/recovery.md),
  [monitoring](../03-operations/monitoring.md).

---

## 2026-12-25 — неоднозначні помилки Facebook `create_post` → `unknown_outcome` (п. 3)

- **Клієнт:** `FacebookApiError` розширено `http_status` і `is_transient`
  (сумісний конструктор); `_parse()` зберігає статус відповіді та
  `error.is_transient` (або HTTP ≥ 500). Лише `create_post()` перекладає
  неоднозначні помилки в `FacebookUnknownOutcome`: HTTP 5xx,
  `error.is_transient=true`, Graph code 1/2, транспортний таймаут, нечитабельна
  відповідь або відсутній `id` — рівно одна спроба, без автоповтору.
  Визначені 4xx і явні Graph-помилки (100, 190, 200, 10, 803…) лишаються
  `FacebookApiError` → `failed` і повторюються наступним запуском.
- **Rate-limit:** коди `4, 17, 32, 613` для `create_post` і upload як і раніше
  повторюються до 3 спроб; після вичерпання — `FacebookApiError`, не
  `unknown_outcome`. `upload_unpublished_photo` не перекладається в unknown:
  будь-яка його помилка лишається retryable `failed` (видимого поста ще немає).
  `_publish_to_channel()` зберігає семантику: `FacebookUnknownOutcome` →
  `unknown_outcome`, інші винятки → `failed`.
- **Тести:** додано HTTP 500/transient/code 1,2/нечитабельну відповідь/відсутній
  id для `create_post`, визначені 190/100/200/10, rate-limit 4/17/32/613 та
  вичерпання, метадані `http_status`/`is_transient` для upload, а також
  apply/runner-сценарії: `unknown_outcome` з алертом категорії `unknown_outcome`
  без повторного upload/create, definitive `failed` із доганянням, upload 5xx →
  `failed`. `test_facebook_client.py`, `test_stats_digest_apply.py`,
  `test_stats_digest_runner.py` — **110 passed**; ruff/format зелені.
- **Документація:** [facebook](../02-spec/facebook.md) (§4),
  [configuration](../04-reference/configuration.md) (§4),
  [stats-digest-plan](../02-spec/stats-digest-plan.md) (§6.2, §8).

---

## 2026-12-25 — нормалізація статусу тижневої Telegram-серії зі слотів (п. 2)

- **Джерело істини:** для тижневої Telegram-серії рішення `apply_digest()`
  більше не залежать від збережених `telegram.status`, `telegram.remote_id`,
  `telegram.published_at` чи `publications[].status`. `_is_unknown()` перевіряє
  лише наявність `unknown_outcome` в активному слоті; `status`, `remote_id`
  (перший підтверджений id у канонічному порядку), `published_at` (з позначок
  слотів, якщо порожнє) і `unknown_at` виводяться з `telegram.posts`.
- **Нормалізація:** `reconcile_publication_state(record, state, kind, period,
  configured, *, dry_run=False)` викликається на початку `apply_digest()` після
  `find_publication()`, до `same_source`/`replace`/`pending`. Вона перераховує
  `publications[].status` через `_record_status(record, configured)` й просуває
  `last_weekly`/`last_monthly`, коли запис став `published`. Live-запуск пише
  виправлення один раз (у штатному записі або в гілці `already_published`),
  `--dry-run` показує виведений стан у звіті, нічого не змінюючи. `channel_view()`
  також показує виведені зі слотів поля до будь-якого запису.
- **Оператору:** достатньо виправити `telegram.posts.<slot>` — внести
  підтверджений `{remote_id, published_at}` або скинути слот у `null`.
  Наступний запуск сам нормалізує `telegram.status`, `remote_id`,
  `published_at`, `unknown_at`, `publications[].status` і `last_*`. Слоти з
  `unknown_outcome` автоматично не скидаються; весь `telegram` для повтору не
  скидається. Старі одиночні записи W51 без `posts` лишаються незмінними.
- **Тести:** додано сценарії зі застарілим `telegram.status = unknown_outcome`
  (dry-run → `already_published`, live без викликів каналів, один запис журналу,
  `last_weekly`), скиданням оператором `gpv` у `null` (доганяється лише `gpv`),
  `partial` + `unknown_outcome` у `gpv_followup`, старим W51 і runner-звітом.
  Цільові `test_stats_digest_apply.py`, `test_stats_digest_runner.py`,
  `test_digest_state.py` — **146 passed**; ruff/format перевірено.
- **Документація:** [state](../02-spec/state.md),
  [stats-digest-plan](../02-spec/stats-digest-plan.md),
  [runbook](../03-operations/runbook.md),
  [recovery](../03-operations/recovery.md).

---

## 2026-12-23 — статистичні дайджести: readiness-контракт, ревізії, monthly lifecycle і повний pipeline

- **Parser (`cdf6ce9`, на основі `ccf7999`/`6d59bbe`):** додано `src/core/stats_readiness.py`
  (`period_state`/`period_ready`, реекспорт із `stats_guard.py`); `status: ok`
  тепер лише за повного календарного покриття, частковий період — `waiting`;
  `stats_guard` перевіряє календарні `expected_days`, 4–6 фрагментів і суми
  `weeks[]`, узгодженість середніх і відсотків. Стабільні ревізії weekly/monthly:
  семантична зміна → `+1`, нові `generated_at`/`finalized_at` не переписують архів
  і не змінюють ревізію; заморожений архів не переписується. Місячний lifecycle:
  draft-архів зі `status: waiting`, `period.recompute_frozen: false`; showcase
  `stats/monthly.json` лише для повного замороженого місяця; `_stats_ready`
  приймає чернетку; `retention.monthly_completion_grace_days` (типово 7),
  deadline, заморожена чернетка, bootstrap-tail guard, захист сирих архівів,
  телеметрії та `subqueues` до deadline незалежно від наявності draft;
  `run_daily_rollover.py --month YYYY-MM` — ручний backfill (старіші місяці —
  лише архів, останній завершений може оновити showcase);
  `status/stats.json.details.weekly_digest`/`monthly_digest` із точними полями
  `{period, covered_days, expected_days, ready, frozen, revision}` (обʼєкт
  завжди; відсутній архів — `null`, `ready: false`). Нові парсерні тести
  `test_stats_readiness.py` (6), ревізії/draft/grace/backfill/status у
  `test_analytics_rollover.py` (+6 і оновлений
  `test_monthly_rollover_freeze_ready_manifest_and_retention`), паритет гейту в
  `test_stats_guard.py` (+4). Верифікація parser-core: **305 passed** (22.40 s),
  `ruff` і `mypy` (98 файлів) чисті, `validate_schemas` + `term_lint` pass;
  перехід заморозки `recompute_frozen: false→true` рахується семантичною зміною
  (+1 до ревізії), порівняння ігнорує `generated_at`/`finalized_at`/`revision`,
  а `--month` backfill має коди 2 (неповний/майбутній/невалідний) і 1
  (гейт/пошкоджені дані).
- **Publisher:** один pipeline `stats_digest_runner`/`stats_digest_apply` і
  підкоманда `publisher stats-digest` (`--kind`, `--period`, `--dry-run`,
  `--force`, `--replace`, `--state-dir`, `--fixtures`, `--report-out`,
  `--image-out`): тижневе вікно Пн 08:30 — Ср 08:30, місячне з 1-го 09:30
  (ручний `--period` — у своєму вікні, `--force`/`--dry-run` обходять лише
  вікно), `--dry-run`/`--force` ніколи не обходять гейт, коди виходу 0 для
  `ok`/`waiting_for_complete_month`/`skipped`/`dry_run`, 1 для `blocked`/`failed`.
  Додано `digest_state.py` і `schemas/DIGEST_STATE_v1.schema.json`
  (`digest-state.json` на гілці `state` поза retention): ідемпотентність за
  `kind`+`period`, часткова публікація по каналах, `unknown_outcome`,
  `post_publish_changes` + один дедуплікований алерт, `--replace` новим постом
  зі збереженням `previous_remote_ids`, політика «опублікований пост не
  редагується». Місячне очікування: до deadline — `waiting_for_complete_month`
  без алерту й щоденний повтор, на/після deadline — `blocked` + алерт
  `monthly_overdue`; помилка цілісності/гейту — алерт `gate`. Тексти постів і
  алертів — у `messages/uk.yml` (`stats_digest.*`), картка 1080×1350 —
  детермінований Pillow-рендер (7 стовпчиків ГПВ / 4–6 фрагментів місяця),
  підпис Telegram ≤ 1024 символів, частковий payload не рендериться. Workflow
  `.github/workflows/stats-digest.yml`: `workflow_dispatch` (`kind`, `period`,
  `dry_run`, `force`, `replace`), резервний `schedule`, `concurrency:
  stats-digest`, `contents: write`, checkout `main` + `state`, коміт лише гілки
  `state` (`digest-state.json`, `stats-digest-report.json`), без `feed` і
  артефактів. `state.json` дайджести не змінюють.
- **Bootstrap-поріг `auto`:** додано `--monthly-start-period` / параметр
  `monthly_start_period` (типово `2026-12`). Автоматичний `auto` пропускає
  очікувані місяці до порогу станом `skipped_before_bootstrap` без fetch,
  алерту й запису; явний `--period`/`--kind monthly` не фільтрується, порожнє
  значення вимикає фільтр. Це прибирає хибний overdue-алерт за перехідний
  `2026-11`; додано 5 тестів runner/CLI.
- **Документація:** [stats-digest-plan](../02-spec/stats-digest-plan.md)
  переписано як нормативну специфікацію реалізованого модуля (готовність
  періоду, вікна, гейт, політика після публікації, місячний lifecycle, картка,
  CLI/звіт, workflow, алерти, відкриті пункти);
  [parser-stats-changes](../02-spec/parser-stats-changes.md) доповнено
  readiness-контрактом, ревізіями, draft/showcase/grace, `--month`,
  `status/stats.json` і парсерними тестами; [state §10](../02-spec/state.md)
  описує `digest-state.json`; оновлено `channels`, `vision`, `day-journal`,
  `monitoring §10`, `runbook §10`, `recovery §7`, `modes-and-flags §6`, `cli`,
  `configuration`, `messages`, `verification §6`, `README`, `roadmap` (A14),
  `glossary` і `terminology` (`term.stats_digest`, `term.monthly_digest`,
  `term.weekly_digest` → canonical). Реєстри: `REQ-STATS-003`…`006`,
  `INV-STATS-002`/`003`; перевірено трасування тестів.
- **Живий стан:** картку тижневого й місячного дайджесту візуально схвалено
  власником 2026-12-23 (`stats-monthly-2026-12.png`), golden-еталонів ще
  немає. Парсерні зміни закомічено й надіслано (`cdf6ce9`, `45fd8ee`),
  Publisher — `3f5295f` (fix workflow), `d57cb14` (bootstrap-поріг) і наступні
  docs-коміти; `CONTRACT.lock.yml` і знімок схем — на `cdf6ce9`.
  **Тестовий випуск W51 опубліковано 23.12:** `workflow_dispatch`
  (`kind=weekly`, `period=2026-W51`, `force=true`); перший прогін
  `51320289780` опублікував Facebook (`remote_id 1358327224024741_122135737851479201`)
  і дав Telegram `unknown_outcome`. Публічний `@SvitloSkJournal` перевірено —
  поста не було; `digest-state.json` вручну скориговано (`telegram: null`,
  Facebook id збережено), повторний прогін `51321198726` опублікував Telegram
  (`message_id 2086`), третій `51321854880` — `already_published` без дублів.
  Стан: `last_weekly=2026-W51`, `status=published`. Auto `dry-run`
  `51319966732` після fix пройшов: weekly `dry_run`, monthly `2026-11`
  `skipped_before_bootstrap`, exit 0. Офіційні W52 (28.12) і місячний 2026-12
  (після 1.01.2027) ще попереду.
- **Перевірки:** `pytest` Publisher — **502 passed** (повний набір, включно з
  наявними Playwright-тестами графіки; запущено з робочим `TEMP`/`--basetemp`
  у `tmp/`, тимчасові артефакти прибрано); Parser — **305 passed**; `ruff check`
  і `ruff format --check` (`src tests tools`) — clean; `mypy src tools` — clean
  (49 файлів); `sync_parser_contract.py --local-only` — snapshot == lock
  (7 схем); `doc_contract.py --write` і `doc_contract.py` — **пройдено**
  (69 вимог: 68 `implemented`, 1 `planned`; 22 інваріанти; 313 посилань;
  трасування тестів зелене); `check_docs.py` — **пройдено**; `term_lint.py` —
  passed (128 термінів, 12/12 enum-наборів, 0 заборонених синонімів);
  `term_render.py --check` — passed. Smoke: `publisher stats-digest --kind
  weekly --period 2026-W51 --dry-run --fixtures tests/fixtures/digest` — exit 0,
  gate passed, PNG і звіт записано лише в явно вказані шляхи, `digest-state.json`
  не створено. CI Publisher і Parser після push — success (для `d57cb14`
  перевірка нижче/в worklog).

---

## 2026-12-22 — статистика: контракт 1.1, stats_source і гейт

- **Parser (`4c84f41`, `6d59bbe`):** додано місячну аналітику, архіви
  `stats/weekly/<week>`/`stats/monthly/<month>` із канонічним SHA-256,
  `data_contract 1.1`, `stats-monthly.schema.json`, retention 35 діб / 14
  місяців. У `6d59bbe` закрито зауваження ревʼю: частковий місяць не
  заморожується завчасно, `unique_houses_*` канонізуються зі збереженням
  `unmatched`, `weeks[].coverage` враховує всі три контури, бітий UTF-8 не
  валить маніфест, знімки `subqueues` захищено до заморозки місяця.
- **Живий стан:** маніфест 22.12 15:02 віддає `data_contract 1.1`,
  `stats/monthly`, `stats/monthly/2026-11` і `stats/weekly/2026-W49…W51`;
  SHA-256 збігається з канонічним. `StatsSource` наживо: W51 проходить
  integrity/gate, `2026-11` проходить integrity, але гейт блокує (`1/30`) —
  це перехідний старий артефакт, `recompute_frozen: true`; його треба
  пересобрати або прибрати.
- **Контракт Publisher:** `sync_parser_contract.py` тепер вендорить 7 схем,
  включно зі `stats-weekly.schema.json` і `stats-monthly.schema.json`;
  знімок і `CONTRACT.lock.yml` оновлено на `6d59bbe`; `CONTRACT.md`,
  `schemas/parser/README.md`, `source-contract.md` і `REQ-SRC-008` —
  актуальні (`minor: 1`).
- **Код Publisher:** додано [`stats_source.py`](../../src/publisher/stats_source.py)
  (архів має пріоритет, перевірка шляху, схеми, періоду, статусу, SHA;
  fallback лише за відсутності архівного запису) і
  [`stats_digest.py`](../../src/publisher/stats_digest.py) (очікуваний
  період, гейт повноти й інваріантів, DST-межі 25/175/775,
  `GateDecision`). Додано `REQ-STATS-001`, `REQ-STATS-002`, `INV-STATS-001`.
- **Документація:** [stats-digest-plan](../02-spec/stats-digest-plan.md) і
  [parser-stats-changes](../02-spec/parser-stats-changes.md) вирівняно з
  фактичним контрактом: `expected_days`, `avg_daily_hours_per_affected_house`,
  `4–6` фрагментів, `25/175/775`, без `days_in_month`/`avg_hours_per_day`,
  етапи 2.1 і 2.4 позначено виконаними; roadmap/README — дайджести в роботі.
- **Перевірки:** 19 нових тестів `stats_source`/гейту (29 разом із
  канонічними, source і parser-contract) — passed; `ruff check`,
  `ruff format --check`, `mypy src tools`, `doc_contract`, `check_docs`,
  `term_lint`, `term_render --check`, `sync_parser_contract --local-only/--check`
  — зелені. Повний локальний pytest обмежений sandbox (`tmp_path`/Playwright);
  це не змінює обсяг нових тестів.

---

## 2026-12-22 — бриф змін парсера для статистичних дайджестів

- Перевірено Parser `main` [`603e115`](https://github.com/ATomchuk/Parser-SvitloSk-2/commit/603e115)
  і живий W51: інваріант `affected_houses <= total_houses` уже виправлено
  (`14 884 / 14 884`, по округах `affected == total`); тиждень перезібрано
  22.12. `stats/monthly.json` і `archive/stats/monthly` ще відсутні; архіви
  `archive/stats/weekly/*` не входять у `manifest.datasets`.
- Створено окремий бриф [parser-stats-changes](../02-spec/parser-stats-changes.md)
  для Parser-SvitloSk-2: що вже зроблено, що додати (`monthly`, архіви,
  SHA-256/маніфест, retention, `stats_guard` для місяця, тести), у яких
  файлах і функціях, як перевірити.
- Уточнено [stats-digest-plan](../02-spec/stats-digest-plan.md): виправлення
  W51 позначено виконаним; виправлено метрику
  `avg_daily_hours_per_affected_house`; `weeks[]` — календарні фрагменти
  місяця, а не ISO-тижні; рекомендовано архівні записи безпосередньо в
  `manifest.datasets`.

---

## 2026-12-21 — A5–A11 (A8 технічно) і A13: сторож, drift, дизайн, тести, документація

- **A5 — cron-job.org/PAT (ручні дії власника):** PAT `publisher-cron-dispatch`
  перевірено (до 2027-12-17, лише цей репозиторій, `Actions: Read and write`);
  обидві задачі cron-job.org працюють; увімкнено email-сповіщення після двох
  збоїв і про відновлення; нагадування — 2027-11-01 і 2027-12-01.
  `healthchecks.io` і 2FA на cron-job.org відкладено в A12.
- **A6 — сторож (`901530b`):** алерт у Telegram при `exit 2` без технічних
  подробиць; перевірка `publisher.data_age_seconds` (поріг 360 хв,
  `--max-data-age-minutes`); дедуплікація повторів за попереднім завершеним
  прогоном `watchdog.yml` (`--dedup-workflow`, fail-open).
- **A7 — drift (`03133aa`):** при розбіжності контракту парсера створюється
  дедуплікований GitHub Issue і надсилається Telegram-алерт; публікації не
  блокуються. Лок схем освіжено на `925dd3a`.
- **A8 технічно (`afbdeb2`):** константи обкладинок і статус-картки читаються з
  `design.json`; усі 17 golden-еталонів переведено на `1.8`; додано тести
  5–6 періодів; п. 8 §13 (перегляд на телефонах) лишається за власником.
- **A9 (`67ae2f6`):** schema-invalid маніфест/зріз, пошкоджений стан і зникла
  подія end-to-end, workflow-тести `REQ-STATE-002`/`REQ-FEED-006`,
  `REQ-GRAPH-003 → full`, `ruff`/`mypy --strict` для всіх `tools/*`; допуск
  статус-карток вирівняно під Linux FreeType. CI `50763276813` — success.
- **A13 наживо:** ротація порожнього 20.12 створила `journal/2026-12-20.json` з
  `entries: []` і заархівувала 4 матеріали; ГПВ 21.12 заморозився о 20:05 і
  розморожений о 20:16; нічний `partial` о 00:05 перейшов у `ok` о 00:37.
- **A11 — документація:** чотири сторінки зі статусом `decided` переведено на
  `implemented`; вирівняно roadmap, worklog, runbook, monitoring, configuration,
  CLI/tools, data-feed, source-contract, new-community, recovery, state,
  day-journal, README і temp-інструкцію. `REQ-DOC-007` (запуск нової громади)
  переведено в `planned`, бо напрям відкладено (A12). Виправлено
  неузгодженості, які не ловить `doc_contract`: heartbeat v2, заморожування
  фіду без профілю, ризик порожньої памʼяті без гілки `state`, неповний
  перелік заглушок, `429` як визначена відмова, відсутній `archived` у
  переліку станів, ключі Facebook у шаблоні прогнозу. Документаційний коміт
  `9f9fe76`, CI `50810567757` — success.
- **План статистичних дайджестів:** створено
  [stats-digest-plan](../02-spec/stats-digest-plan.md) — покроковий план
  модуля `stats_digest` для тижневих і місячних публікацій у Telegram і
  Facebook. Зафіксовано, що це не новий канал, джерело — `stats` парсера;
  передбачено контракт із парсером (`stats/monthly.json`, `stats/index.json`,
  виправлення інваріанта W51), гейт якості, `digest-state.json`,
  `stats-digest.yml`, дизайн 1080×1350 і етапи 0–6. Уточнено
  [channels](../01-product/channels.md), [vision](../01-product/vision.md),
  [day-journal](../01-product/day-journal.md) і A12
  [roadmap](../00-roadmap.md).

---

## 2026-12-20 — аудит і закриття чотирьох пріоритетних пунктів

- **Аудит реалізації** (read-only, `f48f903`): 61 вимога `implemented`
  (43 full / 14 partial / 4 missing), 19 інваріантів, 203 pytest-тести; за добу
  168 прогонів, усі Publisher/Watchdog success. Звіт —
  [audit-2026-12-20](audit-2026-12-20.md); реєстр відкритих пунктів —
  [roadmap §11](../00-roadmap.md). Підтверджено наживо ротацію 19→20.12
  (00:04:07; журнал 19.12 — 9 подій), порожній 20.12 (0 подій), короткий текст
  Facebook-поста (`Станом на 12:05 знеструмлень немає.`) і прогноз 21.12 без
  ГПВ (`waiting`).
- **Коміт `0dee1af` — чотири виправлення:**
  - `publisher.yml`: коміти `feed`/`state` виконуються й після збою важкої фази
    (`if: always()` + перевірка checkout), `run.lock.json` прибирається перед
    комітом state, невикористовуваний `repository_dispatch` прибрано;
    `REQ-OPS-010`, `tests/test_workflows.py`.
  - `moderation-worker`: `WEBHOOK_SECRET` обовʼязковий (500 без нього, 401 з
    невірним), назви секрету уніфіковано, 4 Node-тести й крок CI;
    `REQ-TEL-016`.
  - `apply_retention` прибирає `journal/*.json` і `reports/*.jsonl`, старші за
    35 діб (`REQ-STATE-003`, тест).
  - `feed_fingerprint`: після 20:00, поки ГПВ на завтра не опубліковано, кожен
    запуск форсується `gpv_pending` (до 00:00), а не лише вікном 20:00–20:29
    (`REQ-OPS-004`, 5 тестів).
- **Документація:** вирівняно `runbook` (gates, `PUBLISHER_FORCE=true`, коміти
  після збою, retention файлів, PAT до 2027-12-17, cron-job.org —
  критична інфраструктура), `monitoring`, `configuration` (лок існує),
  `day-journal` (аномалія не фіксується; стани не маркуються), `territories`
  (`REQ-TEL-012` покритий), `state` (retention файлів), `tools`, `telegram`
  (fail-closed webhook); реєстр — 63 вимоги.
- **Публікація:** `0dee1af` (код+тести), `fbd1ffc` (аудит+docs), `1e61557`
  (нормалізація LF у `00-roadmap.md`). CI `50629634552` на `1e61557` —
  **success**: 210 pytest + 4 Node-тести. Перший CI `50628993991` на `fbd1ffc`
  упав лише через застарілий `i18n-status.yml` (CRLF у робочій копії roadmap
  проти LF у git); виправлено `1e61557`.
- **Фінальний запис:** docs-коміт `9cbf585` — CI `50630623777` **success**.
- **Інструкція власнику:** [temp/cron-job-org-pat.md](../../temp/cron-job-org-pat.md)
  — покроково про PAT і cron-job.org (перевірка, нагадування, ротація,
  помилки, опційний dead-man контроль); папка `temp/` синхронізується з
  GitHub. Roadmap §0 — пауза 20.12, 16:35 до перезавантаження ПК.

---

## 2026-12-19 — гейт 20:00 підтверджено наживо

- **Прогін `50521225411`** (cron 20:05, `main` = `729d7ca`):
  `fingerprint: changed=True reason=time_gate` — вечірнє вікно 20:00–20:30
  примусило важку фазу без змін даних; `publisher full: result=ok`.
- **Заморожування:** `frozen_materials` = лише
  `telegram:forecast:gpv:2026-12-20` і `facebook:forecast_gpv:2026-12-20`
  (ГПВ на 20.12 досі `waiting`); `unknown_outcomes: []`; `alert: sent` — один
  алерт, повторні прогони з тим самим набором його не дублюють.
- Активні матеріали 19.12 не змінені; важка фаза в тому ж прогоні прийняла
  живий маніфест із `data_contract` (`result: ok`).
- **Документація:** `00-roadmap.md` — перевірку записано; `data_contract`
  вирівняно окремим комітом `729d7ca` (CI `50519923083`, 203 тести).

---

## 2026-12-19 — `data_contract` і вирівнювання документації

- **Парсер (`b68c02b`, `d25748d`):** `data_contract: {major, minor}` додано до
  схеми маніфесту, парсер віддає `{major: 1, minor: 0}` у `data/manifest.json`;
  нічну подію закріплено тестом `test_overnight_event_preserved_across_two_days`.
- **Паблішер (`741bbc8`):** знімок `manifest.schema.json` і
  `CONTRACT.lock.yml` оновлено; `DataContract` у `source.py`, паблішер приймає
  лише `major: 1`, інший — `SchemaInvalid` і `failed` (fail-closed); без поля
  працює як раніше (`REQ-SRC-008`).
- **Жива перевірка:** маніфест 19:21:34 містить `data_contract`; `feed-only`
  `50518388184` о 19:38 — `result: ok`; `--check` на `925dd3a` — drift не
  виявлено.
- **Документація:** [parser-changes](../02-spec/parser-changes.md) →
  `implemented`; оновлено [source-contract](../02-spec/source-contract.md),
  `schemas/parser/CONTRACT.md`, [README](../README.md), `00-roadmap.md`;
  додано `REQ-SRC-008`, уточнено `REQ-DOC-005`.

---

## 2026-12-19 — закриття порожнього дня

- **Порожній день (`REQ-STATE-005`).** Якщо доба не мала жодної події (обидва
  сьогоднішні набори `ok` і порожні), ротація більше не пропускає її:
  `finalize_day` архівує обкладинку й ГПВ Telegram (підпис обкладинки
  підтверджується), `finalize_day_facebook` архівує денний пост і карусель без
  редагування короткого тексту, а `write_journal` пише `journal/<дата>.json` з
  `entries: []`. Дні до старту журналу (міграція) лишаються на старому шляху.
- **Тести:** `test_close_yesterday_archives_empty_day_materials`,
  `test_finalize_day_facebook_archives_empty_day_posts`,
  `test_write_journal_records_empty_day_covered_by_log`.
- **Документація:** `day-journal.md`, `facebook.md`, `state.md`, реєстр вимог
  (`REQ-STATE-005`), `00-roadmap.md` (пункт 16 закрито).
- **Коміт:** `0a8d0e2` (після ребейзу на `741bbc8`); CI `50513168279` — success
  (203 тести).

---

## 2026-12-19 — порожній Facebook-день і гейт 20:00

- **Facebook, порожній день (`REQ-FB-006`).** Коли обидва сьогоднішні набори
  валідні й порожні, денний пост стає коротким, як у Telegram: рядок журналу з
  датою й тижнем, порожній рядок і `Станом на HH:MM знеструмлень немає.` — без
  рядків підсумку й блоків територій. Прогнозний пост порожнього дня цього
  рядка не отримує. Шаблон — `facebook.empty.no_outages` у каталозі повідомлень;
  тест — `test_empty_day_facebook_post_gets_telegram_no_outages_text`.
- **Гейт 20:00 (`REQ-OPS-004`).** `tools/feed_fingerprint.py` отримав вечірнє
  вікно 20:00–20:30: після 20:00 важка фаза запускається навіть без змін
  даних, щоб `waiting`-ГПВ на завтра заморозився й дав один алерт, а не чекав
  наступної зміни даних парсером (18.12 алерт пішов о 21:07 замість 20:05).
  Тести: `test_evening_gate_forces_gpv_check_at_2000`,
  `test_evening_gate_is_closed_after_2030`.
- **Документація:** оновлено `facebook.md`, `territories.md`,
  `day-journal.md`, `runbook.md`, `monitoring.md`, `tools.md`, `messages.md`,
  реєстр вимог (додано `REQ-FB-006`, уточнено `REQ-FB-004` і `REQ-OPS-004`),
  `00-roadmap.md` (беклог і точка продовження).
- **Коміти:** `ce2b29c` (Facebook, порожній день), `62e1d25` (гейт 20:00),
  `009fe21` (документація); CI `50507609049` — success (196 тестів).

---

## 2026-12-19 — Facebook-частини, 35 діб retention і вирівнювання документації

- **Facebook.** Денний або прогнозний текст понад 63 206 символів ділиться між
  блоками адрес на кілька постів: перший зберігає обкладинку й базовий ключ,
  наступні створюються без зображення під `:part2`, `:part3`… і повторюють
  контекст території/населеного пункту; у кожному є рядок `продовження N/M`,
  трейлер прогнозу — лише в останньому. Наприкінці доби частини створюються
  або прибираються за потреби; незмінені пости не перестворюються. Текстовий
  пост без фото створюється без `attached_media` (`REQ-FB-005`).
- **Retention.** `close_yesterday` більше не прибирає Telegram-тексти старші за
  вчора: усі матеріали живуть до порога 35 діб, прибирання виконує
  `apply_retention` (ADR-0006). Тест перевіряє і збереження під час ротації, і
  видалення після вікна.
- **Документація.** Завершено вирівнювання docs↔код: реєстр вимог (58),
  інваріанти (19), `parser-changes.md`, трасування «вимога/інваріант → тест» у
  `doc_contract`, нові тести адресних статусів, пошкодженого стану,
  `tomorrow: unavailable`, лімітів; рішення за пунктом 13 (нічна подія в
  кожному дні, де її віддає джерело) внесено в `territories` і `day-journal`.
- **Тригер.** Документацію виправлено: парсер викликає `workflow_dispatch`
  через API, а не `repository_dispatch` (`runbook`, `new-community`, ADR-0009).
- **Перевірка переходу 18→19.12.** Ротація о 00:04; `journal/2026-12-18.json` —
  7 планових подій; фінальні тексти містять усі 7/7 `event_uids`; 18.12
  заархівовано, 19.12 створено в порядку; ГПВ 19.12 прийшов о 22:01, до того
  `frozen` і один алерт; один збій о 22:01:30 (мережа GitHub) закрито cron о
  22:05. Виміряні денні Facebook-тексти: 16.12 — 8 834, 17.12 — 15 652,
  18.12 — 7 097, 19.12 — 17 179 символів проти ліміту 63 206.
- **Коміти:** `33090cb` (Facebook-частини й docs), `6f7e93a` (retention);
  CI `50494367257` — success.

---

## 2026-12-16 — каталог повідомлень продукту й підготовка двомовності (ADR-0007)

- Створено `messages/uk.yml` (~70 ключів) і `src/publisher/messages.py`: усі
  видимі тексти постів, підписів ГПВ, статус-картки й алертів рендеряться з
  каталогу; відсутній ключ або плейсхолдер — помилка (fail-closed), а не
  частково перекладений пост.
- `term_lint` отримав правило: кириличний літерал у `src/` поза каталогом —
  порушення. Винятки задокументовані: docstring, `src/publisher/graphics/`
  (SVG-текст затвердженого дизайну) і маркер `# i18n:`.
- Документація готова до перекладу: `docs/_data/i18n-status.yml` генерує
  `doc_contract.py --write` (SHA-256 кожної української сторінки); паритет
  `docs/en/` перевірятиметься автоматично, щойно зʼявиться переклад.
- `ADR-0007` → `accepted`; `REQ-DOC-003` → `implemented` (повне покриття),
  `REQ-DOC-004` → `implemented` (часткове: перекладу ще немає).
- Додано сторінку [каталог повідомлень](../04-reference/messages.md) і
  `tests/test_messages.py`.
- Перевірено наживо 2026-12-16 17:24 (прогін `49832181550`, `full` + `force`):
  `result: ok`, `frozen: []`, `unknown: []`; Facebook без змін (3 skipped);
  у Telegram одна правка — це статус-пост із новою міткою часу, решта 15
  матеріалів байт-у-байт збіглася з попереднім текстом, тобто каталог не
  змінив жодного видимого рядка.

---

## 2026-12-16 — контракт із парсером: знімок, лок і drift-чек (ADR-0008)

- `schemas/parser/CONTRACT.lock.yml` фіксує джерело (репозиторій, гілка
  `main`, коміт, час), хеші пʼяти схем, за якими валідується кожен запуск, і
  очікувану версію маніфесту (`1.0`) з гілки `data`. Правила — у
  `schemas/parser/CONTRACT.md`.
- `tools/sync_parser_contract.py`: `--write` оновлює знімок і лок; `--check`
  порівнює з живим парсером (схеми, версія маніфесту, сумісність
  `data_contract.major`); `--local-only` звіряє знімок із локом офлайн.
- `--local-only` додано в CI (ручна правка схем без оновлення лока падає), а
  `--check` — у новий щоденний воркфлоу `parser-contract-drift.yml`; дрейф
  червоніє, але не блокує публікації (паблішер працює на зафіксованому знімку).
- ADR-0008 переведено в `accepted`; вимога `REQ-DOC-005` — `implemented`
  (часткове покриття: лишається синхронне додавання поля `data_contract` у
  маніфест і схему парсера).
- Перевірено наживо: CI `49818695886` — success (крок `--local-only` у складі
  перевірок); ручний запуск щоденного `parser-contract-drift` `49819500676` —
  success, `drift не виявлено (commit 98c4916aadb6, manifest '1.0')`.

---

## 2026-12-16 — ідентичність громади з профілю (беклог, пункт 7)

- `DATA_FEED_DAILY_v1`: `community.id` більше не `const`, а формат КАТОТТГ
  (`^UA[0-9]{17}$`) — схема не фіксує конкретну громаду, реплікація не потребує
  правок схеми.
- `feed.build_daily` більше не має запасних назв громади: ідентичність
  передається з профілю, а без профілю фід не публікується (fail-closed,
  чинна версія лишається, адміністратор отримує алерт).
- Заголовок поста міста й короткий текст «знеструмлень немає» беруться з
  профілю; якщо профіль недоступний — матеріал заморожується, а не показує
  назву з літерала.
- Вимоги `REQ-SRC-005` (повне покриття) і нова `REQ-SRC-007` — `implemented`;
  інваріант `INV-SRC-004` має тести.
- Розгорнуто й перевірено наживо 2026-12-16 13:38 (прогін `49809901981`):
  `result: ok`, фід віддає `community.id`/`name` з профілю (значення ті самі,
  але вже похідні), обидва дні `ready`. Додатково підтверджено ADR-0002:
  прогноз на 17.12 створено під ключами `telegram:forecast:cover|city|okrug`
  і `facebook:forecast_post`, а денних ключів на 17.12 ще немає — саме як
  задумано.

---

## 2026-12-16 — Pillow 13.0.0: усі попередження Dependabot закрито

- Усі 100 відкритих попереджень Dependabot стосувалися Pillow (9 критичних,
  60 високих, 31 середнє); найстрогіша вимога — версія 13.0.0. Залежність
  оновлено з 11.3.0 до 13.0.0, обмеження в `pyproject.toml` — `pillow>=13,<14`.
- Локальна перевірка з Pillow 13: детермінізм статус-картки, декодування QR і
  юніт-тести проходять; байтовий golden статус-картки й далі пропускається
  (еталон зафіксований на версії дизайну 1.5).
- CI `49801832087` — success (повний pytest із Chromium-еталонами).
- Живий прогін `49802389108`: `result: ok`; статус-пост перестворено один раз,
  бо змінився PNG-енкодер (вміст пікселів той самий) — штатна транзакційна
  заміна.
- Dependabot після оновлення: **0 відкритих попереджень**.

---

## 2026-12-16 — GitHub Actions на Node.js 24

- `actions/checkout@v4` → `@v7`, `actions/cache@v4` → `@v6`,
  `astral-sh/setup-uv@v5` → `@v10.4.2` (у setup-uv немає рухливого тегу `v10`,
  тому версія закріплена точно). Логіка воркфлоу не змінювалася.
- Перевірено: CI, `publisher` і `watchdog` пройшли на нових версіях; попередження
  про Node.js 20 зникли.

---

## 2026-12-16 — беклог коректності: аномалія canceled+active, expired ГПВ, алерти статусів і фіду

- Адресний зріз зі статусом `canceled`, що містить активні події, тепер є
  помилкою цілісності (`canceled_with_active`): з нього нічого не публікується,
  причина потрапляє в алерт як помилка набору (ТЗ 2.6).
- Рендер ГПВ відмовляє для будь-якого статусу, крім `initial`/`updated`/
  `canceled`: графік за минулу дату (`expired`) більше не може намалюватися, а
  залежне фото заморожується з алертом.
- Новий алерт «набори даних не підтверджені» для `stale`/`canceled` та інших
  не-тихих статусів; `waiting` і `expired` не шумлять.
- Канал даних додає до звіту ключі `feed:tomorrow_unavailable` і
  `feed:today_stale`, коли вміст справді змінився — проблемний день більше не
  проходить мовчки; незмінний фід повторно не алертить.
- Вимоги `REQ-SRC-006`, `REQ-TEL-014`, `REQ-FEED-008`, `REQ-OPS-008` додано як
  `implemented`; інваріанти `INV-SRC-003`, `INV-GRAPH-002`, `INV-FEED-003`
  мають тести.

---

## 2026-12-16 — retention 35 діб, знімки журналу й історія звітів (ADR-0006)

- Під час закриття доби виконується прибирання: `day_log` і записи матеріалів,
  старші за 35 діб, видаляються з памʼяті; записи в стані `unknown_outcome` і
  `cleanup_pending` зберігаються до ручного рішення, пости в каналі — недоторкана
  історія.
- Записи, створені до впровадження журналу (старі `active`/`frozen`), одноразово
  переводяться в `archived` з `op_reason: day closed (legacy)`.
- Закрита доба знімається у `journal/<дата>.json` (`kind: svitlosk.journal`), а
  кожен живий запуск дописує рядок у `reports/<дата>.jsonl` на гілці `state`;
  коміт гілки тепер додає всі файли історії.
- Вимогу `REQ-STATE-003` переведено в `implemented` (часткове покриття:
  інтеграційний шлях перевіряється наживо).

---

## 2026-12-16 — повний добовий цикл Facebook (ADR-0004)

- Денний пост Facebook фіналізується при закритті доби з журналу подій: текст
  перебудовується з повного набору подій (завершені й відновлені включно), пост
  переходить у стан `archived`, карусель ГПВ доби теж архівується. Для днів, які
  журнал покриває не повністю, пост лишається як є (шлях міграції).
- `unknown_outcome` у Facebook тепер термінальний, як у Telegram: матеріал не
  повторюється всліпу і не позначається замороженим; сигнал іде в алерт.
- Невдале видалення заміненого поста записується як `cleanup_pending` і
  повторюється наступними запусками (до трьох спроб), після чого `abandoned`.
- Вимогу `REQ-FB-004` переведено в `implemented` (повне покриття тестами).
- Розгорнуто й перевірено наживо 2026-12-16 11:13 (прогін `49761435937`):
  `result: ok`, заморожених і невизначених немає; стан v2 із журналом подій.
  Фіналізація денного поста Facebook відпрацює на ротації 16→17.12, коли журнал
  покриє добу повністю; записи 15.12, створені до впровадження, лишаються
  активними до прибирання в межах ADR-0006.

---

## 2026-12-16 — журнал подій доби, фіналізація і стан archived (ADR-0003)

- Памʼять переведено на схему `STATE_v2`: додано `day_log` (накопичувальний
  журнал подій за цільовими датами), `day_log_started_at` (коли журнал почав
  накопичуватися) і явний стан матеріалу `archived`.
- Кожен прогін з перевіреними зрізами дописує події в журнал: подія
  оновлюється (стан, часи, адреси), але **не зникає**, навіть якщо її вже немає
  в останньому зрізі.
- Закриття доби тепер фіналізує журнал **із журналу подій**: пости редагуються
  до повного тексту дня (завершені, відновлені й скасовані події включно),
  відсутні частини створюються в кінці каналу, зайві — видаляються, підпис
  обкладинки перебудовується з повного підсумку, усі записи стають `archived`.
- Резервний шлях `last_text` лишається для днів, які журнал покриває не повністю
  (перший день після розгортання, міграція); тому перша ніч не втрачає подій,
  що сталися до впровадження.
- Міграція: `state.json` зі схемою v1 читається й підвищується в памʼяті
  (`schema_version: 2`, порожній `day_log`), а не відкидається.
- Вимоги `REQ-TEL-009` і `REQ-STATE-004` переведено в `implemented`;
  `INV-JRN-001` отримав тести; додано `tests/test_daylog.py`.
- Перевірено наживо 2026-12-16 10:48 (прогін `49756953904`): памʼять мігровано
  на `schema_version: 2`, журнал почав накопичення (`day_log_started_at`
  10:48:31, два записи за 16.12), `result: ok`, заморожених і невизначених
  немає. Перша ніч (16→17.12) закриє добу резервним шляхом `last_text`, бо
  журнал покриває день не повністю; з 17.12 фіналізація йде з журналу.

---

## 2026-12-16 — прогнозний набір має власні ключі й видаляється (ADR-0002)

- Прогнозні матеріали Telegram переведено в окремий простір ключів:
  `telegram:forecast:cover:<дата>`, `telegram:forecast:gpv:<дата>`,
  `telegram:forecast:city|okrug|summary:…`. Вони більше **не** стають денним
  набором наступної доби.
- Карусель ГПВ у Facebook на завтра пишеться під `facebook:forecast_gpv:<дата>`,
  а не під денним ключем.
- При закритті доби паблішер **видаляє** всі матеріали з цільовою датою
  «сьогодні» (залишок учорашнього прогнозу) у Telegram і Facebook, а потім
  створює денний набір нової доби заново. Невдале видалення позначається
  `cleanup_pending` і лишається у звіті як заморожене.
- Наслідок: нічний авто-rebuild у штатному циклі більше не потрібен — порядок
  установлюється створенням; механізм лишається страхувальним для денних замін.
- `tools/feed_fingerprint.py` тепер шукає обкладинку прогнозу за новим ключем.
- Вимоги `REQ-TEL-008` і `REQ-FB-004` переведено в `implemented` (FB — частково,
  до ADR-0004); `INV-TEL-002` отримав тести.
- Додатково: кожен прогін видаляє **застарілі** прогнозні пости, чия доба вже
  минула (правило `target_date <= today` і `:forecast` у ключі). Це закриває
  спадок до ADR-0002: прогноз, опублікований під денним ключем, інакше лишився б
  на сторінці назавжди.
- Перевірено наживо 2026-12-16 10:05 (прогін `49749714379`, `full` + `force`):
  застарілий `facebook:forecast_post:2026-12-16` видалено (у звіті
  `facebook.deleted: 1`), заморожених і невизначених матеріалів немає.

---

## 2026-12-16 — контракт каналу даних v2 із heartbeat (ADR-0005)

- `meta.json` переведено на контракт v2 (`DATA_FEED_META_v2.schema.json`):
  `generated_at` (heartbeat кожного успішного запуску, не частіше ніж раз на
  годину), блок `daily` (шлях, сума й розмір опублікованих байтів, версія),
  блок `publisher` (`run_id`, `result`, `data_age_seconds`) і блок `freshness`.
- `publisher.yml`: дешева фаза (перевірка джерела → `daily.json` → `meta.json` →
  heartbeat) виконується **кожним** запуском до fingerprint-гейта; гейт вирішує
  лише важку фазу (рендер, Telegram, Facebook). Коміти гілок `feed` і `state`
  більше не залежать від результату гейта.
- `feed_watchdog.py` переписано: сигнал — вік `meta.generated_at` і
  `publisher.result`, а не час запуску воркфлоу.
- `daily.json` лишається контрактом v1 і переписується лише зі зміною вмісту.
- Вимоги `REQ-FEED-005`, `REQ-FEED-006`, `REQ-FEED-007`, `REQ-OPS-003`
  переведено в `implemented`; додано тести на heartbeat, суму й сторожа.
- Перевірено наживо 2026-12-16: паблішер `49740648787` (дешева фаза + скіп
  важкої), опублікований `meta.json` v2, сторож `49740934479`
  (`stale=False`).

---

## 2026-12-15 — документація стала частиною продукту (крок 1–2)

- Нормативну документацію перенесено в `docs/`: індекс, глосарій, продуктові
  сторінки, специфікації, runbook, журнал рішень (8 ADR), реєстри вимог,
  інваріантів і правил найменування (ADR-0001).
- Додано `tools/doc_contract.py`: перевірка посилань і анкорів (включно з
  кириличними іменами), розвʼязність ID, формат ADR, блоки статусу, заборонені
  синоніми, свіжість згенерованих сторінок і відсутність «сирітських» сторінок.
- У реєстр термінів додано 14 понять журналу доби; довідник перегенеровано.
- Рішення власника від 2026-12-15: прогнозні матеріали мають власні ключі й
  фізично видаляються в кінці доби (ADR-0002); журнал доби накопичувальний і
  фіналізується в кінці доби (ADR-0003); Facebook — повноцінний канал з історією
  (ADR-0004); канал даних завжди актуальний, контракт v2 з heartbeat (ADR-0005);
  історія в системі — 35 діб, майбутній тижневий канал (ADR-0006).
- Кореневий ТЗ, дизайн-пакет і цей CHANGELOG перенесено в `docs/`; дублікати
  машинних схем у корені прибрано (єдиний дім — `schemas/`).
- Живе спостереження 15.12 (19:36): паблішер повністю перебудував набір доби
  (створено 14, видалено 14) — це підтвердило потребу ADR-0002/ADR-0003.

---

### Прогнозні пости без рядка-маркера над населеними пунктами (15.12.2026)

- Рішення власника: рядок `ПРОГНОЗ · ДД.ММ.РРРР` над кожним населеним пунктом у прогнозних текстах прибрано. Прогнозні пости (Telegram місто/округи/підсумок і текст Facebook-поста, що будується з тих самих чернеток) починаються одразу із заголовка; лишаються кінцевий рядок `Попередні дані, можливі зміни.` і позначка `ПРОГНОЗ` в обкладинці доби. ТЗ §4.1/§5/§11 синхронізовано, твердження в `test_telegram_materials.py` замінено перевіркою відсутності маркера.

### Прогноз після 12:00: fingerprint-гейт не пропускає запуск без завтрашнього набору (15.12.2026)

- Живий пропуск 15.12.2026: дані на завтра були готові (`emergency/tomorrow` і `planned/tomorrow` — `ok`), але прогнозний набір не опублікувався — усі запуски до 12:00 коректно пропускали прогноз, після 12:00 запуску не було (парсер шле dispatch лише за нових даних, страхувальний schedule у GitHub Actions спрацював усього тричі за історію), а fingerprint-гейт відсікав би і його: sha незмінні, часове вікно 12:00–12:30 уже минуло. Набір опубліковано ручним `full`+`force`.
- `tools/feed_fingerprint.py`: додано state-aware причину `forecast_pending` / `today_pending` — запуск примушується, доки у стані немає опублікованої (з `remote_id`) обкладинки потрібної доби (завтрашньої після 12:00 Europe/Kyiv; сьогоднішньої до 12:00, включно з Facebook cover/forecast, якщо Facebook у вжитку). Вікна 12:00–12:30 / 00:00–00:30 і пріоритет `datasets_changed` збережено; без `--previous-state` працює стара логіка.
- Воркфлоу `publisher.yml` передає гейту `state_branch/state.json`; ТЗ §8 доповнено винятком за станом пам'яті; додано `tests/test_feed_fingerprint.py`.

### Facebook без статус-поста: чотири матеріали (14.12.2026)

- Рішення власника: у Facebook статус-пост не публікується. Обсяг фази 2 звужено з п'яти матеріалів до чотирьох — пости «Сьогодні» і «Прогноз на завтра» з обкладинками 1200×630 та дві каруселі ГПВ. ТЗ §1.3/§4.3 і README синхронізовано; статус-пост лишається тільки в Telegram (§4.1).

### Дизайн 1.8 фіналізовано: golden-еталони Facebook (14.12.2026)

- Власник затвердив кандидата 1.8 включно з ревізією (уніфіковані бейджі дати каруселі за зразком обкладинки, плашка підчерг 24 px, мотив лампочки каруселі на обкладинках замість капсул). Додано 10 golden-еталони: `cover-facebook-today/tomorrow.png` і `carousel-{today,tomorrow}-{01-cover,02-queues-1,03-queues-2,04-queues-3}.png`; хеші — у `render-params.json`, розмірні очікування — у `check_docs.py`, відповідність рендеру еталонам із крос-платформеним допуском (Chromium AA) перевіряє тест у `tests/test_facebook_graphics.py`.
- Формулювання «кандидат» знято в дизайн-пакеті §2.3, ТЗ §4.3 і примітках `design.json` (хеш у MANIFEST оновлено). Залишається з фази 2: тексти й публікація Graph API, доступ власника до сторінки (B4).

### Facebook (фаза 2, B4): дизайн-кандидат 1.8 — полотна й рендерери (14.12.2026, на затвердженні)

- `design.json`: `design_version` 1.7 → 1.8 (кандидат); нові полотна `facebook_cover` 1200×630 і `facebook_carousel_card` 1440×1440; блоки геометрії `facebook_cover` (нова розкладка за елементами Telegram-обкладинки) і `facebook_carousel` (транспони розкладки прототипу власника v0.6). Хеш `design.json` у `MANIFEST.sha256` оновлено.
- Нові рендерери `src/publisher/graphics/facebook_cover.py` і `facebook_carousel.py`: обкладинка текстових постів 1200×630; карусель ГПВ із 4 карток (обкладинка з QR + 3 сторінки по 4 підчерги) в одному процесі браузера. Адаптації прототипу до норм паблішера: вбудовані шрифти `design/fonts/`, канонічна легенда, дата без «року», фіксований час створення, растровий QR із гейтом декодування, гейти даних як у Telegram-ГПВ, вхід — валідована модель `GpvSlice`.
- Кандидати на затвердження власником рендерено в `tmp/facebook-candidates/` (обкладинки й обидві каруселі з фікстур, повні PNG + прев'ю 360 px); golden-еталони Facebook додадуться фінальним комітом після затвердження. Публікація у Facebook (Graph API) і доступ до сторінки — наступні кроки B4.

### Прогнозний ГПВ увечері: денний `waiting` — не проблема (14.12.2026)

- Графік ГПВ на завтра джерело публікує лише ввечері. До 20:00 `Europe/Kyiv` статус `gpv/tomorrow: waiting` паблішер тепер трактує як штатне очікування: прогнозний набір після 12:00 (обкладинка й адресні пости) публікується без фото ГПВ на завтра, без запису в frozen і без алерту (§5, §9.2).
- Після 20:00 відсутній графік — frozen зі сповіщенням, як і раніше; помилки даних гірше за `waiting` (відсутній/битий набір) заморожуються одразу в будь-який час. Поріг — константа `GPV_TOMORROW_EXPECTED_HOUR` у `photo_materials.py`.
- Підстава з живого запуску 14.12.2026: полуденний перехід о 12:06 пройшов чисто, але `gpv/tomorrow` лишився `waiting`, і система надіслала хибне «УВАГА» про заморожений матеріал, якого вдень ще не може існувати.

### Алерти адміністратора (§9.2) і сторож свіжості (14.12.2026)

- Новий модуль `src/publisher/alerts.py`: після кожного живого запуску (`full`/`telegram-only`/`feed-only`, не `dry-run`) одне повідомлення в `TELEGRAM_ADMIN_CHAT_ID` — критичні: недоступні маніфест/пам'ять, `unknown_outcome`; значні: заморожені матеріали, помилки наборів, `unparsed_notice`. Причина повідомляється категорією без сирого внутрішнього тексту; надсилання best-effort і без повторів створення.
- Новий воркфлоу `watchdog.yml` + `tools/feed_watchdog.py`: кожні 30 хв перевіряє через GitHub API час останнього запуску `publisher.yml`; понад 90 хв без запуску — повідомлення адміністратору і невдалий запуск сторожа. Сигнал свідомо не `meta.json`: час фіду змінюється лише зі зміною вмісту (на живому фіді 14.12 «протухав» би на ~10 год за цілком живого паблішера), тож ТЗ §8 переписано під запусковий сигнал; зовнішній cron-job.org лишено можливим дублером.
- README: розділ «Сповіщення та сторож»; виправлено застаріле твердження про окремий приватний репозиторій стану (стан живе на гілці `state` цього репозиторію, B3).

### Графік ГПВ: сірий «завтра» і фікс бейджа, дизайн 1.7 (14.12.2026)

- Графік на завтра отримав нейтральну сіру систему кольорів: градієнтне полотно за стопами обкладинки-завтра, прохолодні рамки/плашки/плашка громади, сірі смужка бейджа й день тижня, графітовий пін; семантика («світло є», «Без відключень») без змін. Геометрія 1.6 не змінена.
- Бейдж дати: виправлено обрізання найдовшого дня тижня («ПОНЕДІЛОК» потребував 344 px за доступних 333 px). Бейдж розширено ліворуч (x 816→756, ширина 424→484, правий край 1240 незмінний), дата 32→36 px, день тижня 25→28 px (tracking 1.8→1.6), відступи роздільника 22→18 px; запас справа ~22 px у найгіршому випадку. Стосується обох варіантів графіка.
- Дизайн затверджено власником 14.12.2026; еталони `golden/gpv-today.png` (оновлено) і `golden/gpv-tomorrow.png` (додано) замінено новими рендерами, хеші в `render-params.json`/дизайн-пакеті синхронізовано.

### Графік ГПВ без футера з QR, дизайн 1.6 (14.12.2026)

- Футер графіка ГПВ із QR-кодом і поясненнями прибрано (рішення власника 14.12.2026): полотно 1280×2464 → 1280×2308, легенда лишається останньою секцією. QR лишається на статус-картці.
- Звільнену висоту частково віддано вмісту: висота рядків 284→300, циферблати (радіус 82→90, капсули 29→32), шрифти шкали 22/20→26/22, номери підчерг 56→62, стеки інтервалів ширші (252→258) із більшими шрифтами плашок; перевірено стрес-кейсом «6 періодів усюди + без відключень».
- Гейт QR-декодування в рендері ГПВ прибрано разом із QR. Дизайн затверджено власником 14.12.2026; еталон `golden/gpv-today.png` і його хеш у `render-params.json`/дизайн-пакеті замінено новим рендером.

### Населені пункти в постах округів і новий порядок статусу (14.12.2026)

- Пости старостинських округів: кожному населеному пункту передує його назва — раніше заголовок-«підзаголовок» губився при розбитті довгих постів. ТЗ §4.1 доповнено шаблоном поста округу; порядок ТЗ §3.2 («місто → округи → села в окрузі → вулиці → інтервали») тепер відповідає фактичному рендеру в усіх випадках, включно з розбиттям на частини.
- Службовий статус-пост: підпис переставлено — QR-код першим («QR-код веде у вебзастосунок SvitloSk.»), далі стан моніторингу й обмеження, останнім — час оновлення журналу (рішення власника 14.12.2026).
- Бот-модератор коментарів (`moderation-worker/`): у групі обговорень тепер видаляє й дзеркальні пости каналу — усі, крім графіків ГПВ, — тож кнопка «Коментувати» в каналі лишається лише під ГПВ; коментарі лишаються лише прямими відповідями під ГПВ (рішення власника 14.12.2026). Виправлено префікс підпису завтрашнього ГПВ («Прогноз погодинних відключень», раніше помилковий «Прогноз графіка…») і додано модерацію відредагованих повідомлень.
- Закріплення постів у каналі скасовано (рішення власника 14.12.2026): паблішер більше не закріплює статус-пост; уже закріплений зніметься сам при заміні картинки або нічному видаленні вчорашнього статусу.
- Естафету доби 13→14.12 підтверджено за гілкою `state`: ротація о 00:03, перебудови набору о 00:03 і 01:05, правка підпису статусу о 06:21; заморожених і невизначених матеріалів немає.

### Дизайн 1.5 (13.12.2026) — збільшені шрифти всіх картинок, кандидати на затвердженні

- За замірами метрик шрифтів збільшено написи там, де є запас місця (обкладинки: дата/день 32/25, заголовок 78, громада 32 у розширеній плашці до x=1100 поверх фону лампочки, логотип 78/76; графік: бейдж 32/25, шапка 62/34, шкала 22/20, номер 56, тривалість 20, мікрозаголовок 19, плашки +2, легенда 25, футер 36/26, системний ID 19; статус: eyebrow 30, стан 74, обмеження 34/52, ID 21, підпис QR 27). Логотип графіка й громада в плашці обкладинки за шириною лишилися на максимумі можливого відповідно до своїх коробок.
- `design_version` 1.4 → 1.5, хеш `design.json` у `MANIFEST.sha256` оновлено. Кандидатів затверджено власником; еталони обкладинок, графіка і статусів замінено новими рендерами, хеші в `render-params.json` оновлено. На статус-картці QR збільшено (рамка 300, код 244, лампочка 56), підпис під ним — двоколірний SvitloSk як у логотипі; прозові розміри в дизайн-пакеті §5–§6 синхронізовано з `design.json`.

### Дизайн 1.4 (13.12.2026) — статус-картинка 1280×560 замість 1280×400

- Причина: мобільна стрічка Telegram обрізає краї надто широких картинок (3.2:1), через що написи й QR статус-картинки зрізалися на телефоні. Новий формат — як у обкладинки, `1280×560` (2.29:1), вміст і шрифти v2 збережено, QR збільшено (рамка 252, код 204, лампочка 48), інтервал обмежень 48.
- `design_version` 1.3 → 1.4; хеш `design.json` у `MANIFEST.sha256` оновлено; еталони `status-*.png` перерендерено, хеші в `render-params.json` оновлено.

### Синхронізація специфікацій із реалізацією (13.12.2026)

- ТЗ §4.1: підсумок по громаді живе в підписі обкладинки (окремий пост — лише коли не вміщується в 1024 символи); підписи обкладинок — «Журнал знеструмлень на {date}.» / «Журнал знеструмлень на {date} ПРОГНОЗ» із короткими рядками «Планові:/Аварійні:»; додано абзац про бота-модератора коментарів (Cloudflare Worker, лишає тільки відповіді під ГПВ).
- ТЗ §4.4/§13 і README: поточна версія дизайну 1.3 (еталони TG замінено), статус B1/B3/B6 — виконано 13.12.2026 (гілки створено, Pages увімкнено, токен і патч парсера в проді, перший запуск і модератор працюють наживо).
- Дизайн-пакет §5–§6: прозові розміри шрифтів синхронізовано з `design.json` редакції 1.3 (бейджі, заголовки, шкала, плашки, футер, обкладинки).

### Підготовка запуску (12.12.2026) — тригери: подія від парсера + сторож

- За замірами ритму парсера (290 змістовних комітів за 4–12.12, медіана інтервалу ~26 хв, пачки ≤5 хв — 23%) обрано гібридну архітектуру запусків (ТЗ §8): основний тригер — `repository_dispatch` від парсера після справжнього коміту даних, страхувальний розклад GitHub щогодини, ручний запуск; зовнішній крон (cron-job.org) — лише сторож свіжості фіду без токена.
- У паблішері додано робочий процес `.github/workflows/publisher.yml` (чекаути гілок `feed`/`state`, дешевий fingerprint-гейт `tools/feed_fingerprint.py` перед важким рендером, коміти в обидві гілки) — до створення гілок і секретів він безпечно пропускає роботу.
- У парсері підготовлено гілку `publisher-dispatch-notify` (локально, не запушено): після коміту даних у 5 процесах — виклик процесу паблішера через API (`workflow_dispatch`, токен лише з правом Actions на репозиторій паблішера), токен-гейт, ніколи не валить публікацію даних. Запуск: створити fine-grained токен → секрет `PUBLISHER_DISPATCH_TOKEN` у парсері → запушити й злити гілку.

### Дизайн 1.3 (12.12.2026) — збільшені шрифти обкладинок і графіка, кандидати v2

- За рішенням власника збільшено розміри написів там, де заміри метрик шрифтів показали запас місця: обкладинки (дата/день тижня 28/23 і 27/22, заголовок 68 обом варіантам, статус-бейдж 21, плашка попередження 24); графік (бейдж 29/23, заголовок 54, громада 31, шкала 20/18, номер 48, тривалість 18, мікрозаголовок 16, плашки +2 px по рядках, легенда 22, футер 34/23). Громада в плашці обкладинки, логотипи і системний ID лишилися — там запасу немає або це фіксована пропорція.
- `design_version` 1.2 → 1.3, хеш `design.json` у `MANIFEST.sha256` оновлено. Кандидатів v2 затверджено власником візуально; еталони TG у `design/golden/` замінено новими рендерами, хеші в `render-params.json` оновлено (статус-еталони без змін).

### Дизайн 1.2 (12.12.2026) — статус-картинка Telegram затверджена

- Нове полотно `status_card` `1280×400` у дизайн-пакеті: щоденна тимчасова картинка статусу (великий стан, обмеження, QR із кольоровою лампочкою в центрі), яку власник затвердив за зразками v2 (збільшені шрифти). Еталони `design/golden/status-*.png`, параметри в `render-params.json`, геометрія в `design.json` (`canvases.status_card`, блок `status_card`); `design_version` 1.1 → 1.2, хеш `design.json` у `MANIFEST.sha256` оновлено.
- Рішення власника щодо QR: у футері графіка ГПВ лишається без змін висоти й еталонів; той самий QR (із лампочкою) стоїть на статус-картці. Статус-пост — щоденний, останній у наборі доби (після прогнозів теж), закріплений угорі каналу, вночі видаляється й в історію не переходить (ТЗ §4.1, §5, §4.4).

### Редакція 3.0 (робоча) 12.12.2026 — скорочення ТЗ до працюючої першої версії

- ТЗ переписано скорочено й простою мовою: перша версія — Telegram + канал даних + графіка; Facebook із каруселлю — друга фаза за дизайном власника з `tmp/facebook-carousel/` (прототип генератора, DESIGN-BRIEF v0.6; локальний матеріал, у репозиторій не входить). Повна редакція 2.0 перенесена в `_archive/` як довідка для другої фази.
- Спрощено експлуатацію (рішення власника 12.12.2026): пам'ять — гілка `state` цього репозиторію замість окремого приватного репозиторію (B3); запуск — опитування кожні 15 хв замість подієвого механізму (B6); джерело даних — тільки Raw (B8); перевірки першої версії скорочено з 33 до головних (§11.1); сторінка статусу й журнали запусків відкладені.
- Захисні інваріанти повної редакції збережено без змін: fail-closed, канонічний SHA-256, стабільні ID, правки без дублів, заборона повтору створень після невизначеного результату.

### Уточнення 12.12.2026 — блокери як production-гейти; розміщення каналу даних

- §12–§13: розробка етапів 1–3 стартує без блокерів; B1/B3/B4 — production-гейти (розміщення фіду, production-стан, публікація Facebook і приймання частини B), а не гейти розробки. Генерацію каналу даних (етап 4) і тексти/логіку Facebook (етап 5) дозволено розробляти й тестувати на моках до зняття гейтів.
- B1 вирішено: гілка `feed` цього репозиторію (каталог `data/`, Pages із цієї гілки); окремий репозиторій фіду не створюється. Стан публікацій, як і раніше, — окремий приватний репозиторій (B3, рішення від 10.12.2026); у розробці — файловий бекенд за тим самим інтерфейсом.
- §10.2: виправлено строк операційного журналу на 14 діб за §9.2 (раніше хибне посилання на 30 днів).

### Рішення 12.12.2026 — Facebook: карусель замість однієї картинки ГПВ

Зафіксовано рішення власника, що **замінює** рішення від 11.12.2026 про одно-картинковий формат ГПВ у Facebook:

- ТЗ §4.3: пости «Графік ГПВ — сьогодні/завтра» стають каруселями з 4 карток `1440×1440` (обкладинка + 3 сторінки по 4 підчерги); текстові пости з обкладинками `1200×630` без змін; додано операції альбому Graph API і вимогу стану альбому.
- ТЗ §6.5: бюджет рендерів розділено за виходами (Telegram ≤4, Facebook ≤8 карток); §11.1 тест 33, §11.2 частина B і §12 етап 5 узгоджено з каруселлю.
- Дизайн-пакет §2.3: полотно ГПВ замінено картками каруселі; еталони й рендерер — робота B4/етапів 3 і 5, прототип у генераторі власника лишається довідковим матеріалом до адаптації.
- Реєстр термінів: додано `term.carousel`, `term.carousel_card`.

### Що змінилося в редакції 1.1

Редакція 1.1 не змінює задуму паблішера. Вона усуває 12 дефектів редакції 1.0, кожен з яких або робив реалізацію неможливою, або гарантовано призводив до помилки в production:

| № | Дефект 1.0 | Виправлення |
|---|---|---|
| 1 | «Стабільний `id` події на основі `event_uid`, `type`, `state`, часів і вулиць» — суперечність: включення `state` робить ID нестабільним, а префіксування `em-` до `event_uid` дає `em-em-…` | §4.2: `id` = `event_uid` без змін |
| 2 | Усі `data/status/*.json` вимагалося валідувати за `status.schema.json`, але 3 з 10 файлів мають інший формат і провалюють схему | §2.3: перелік 7 файлів контурів і 3 сигнальних файлів |
| 3 | Не визначено, що робити з `address_status` ≠ `verified` (у реальних даних трапляється `ambiguous_range`, `unverified_street`) | §3.5 |
| 4 | Не визначено, що робити з адресою `houses: []` (у реальних даних 5 випадків за 8 діб) | §3.5 |
| 5 | `planned/upcoming` згадано, але не описано його `date: null` і `horizon` | §2.3 |
| 6 | `unparsed_notice` у ГПВ-зрізі не використовується, хоча це прямий сигнал неповного розбору | §2.6, §4.4 |
| 7 | Немає точних лімітів Telegram; не розрізняються `editMessageText` / `editMessageCaption` / `editMessageMedia` | §4.1 |
| 8 | Немає обмеження видалення повідомлень у Telegram (48 годин) — механізм `cleanup_pending` не мав причини | §4.1, §5 |
| 9 | jsDelivr із посиланням на гілку (`@pwa`) кешує **12 годин** і не очищується — публікація фіда втрачала б своєчасність; запропонований репозиторій не існує | §4.2 |
| 10 | Не зафіксовано версію Graph API і спосіб редагування фото-поста Facebook | §4.3 |
| 11 | «Стан можна зберігати в runner» залишалося без явної заборони на cache/artifacts, які непридатні як сховище стану | §10.2 |
| 12 | Застосунок читає інший формат з іншого джерела; перехід не був ні вимогою, ні ризиком у ТЗ (у 2.0 знято як залежність) | §4.2, §13 |

Сумісність змін: пункти 1 і 10 змінюють вимоги до вихідних артефактів (ID подій, кроп Facebook). Це не змінює шаблонів постів і погодженого дизайну.

### Що змінилося в редакції 2.0 (10.12.2026)

Редакція 2.0 не змінює погодженого дизайну, шаблонів постів і контракту даних парсера. Вона прибирає залежності, яких не повинно бути, і вирівнює канали:

| № | Було | Стало |
|---|---|---|
| 1 | Третій вихід названо «PWA» й описано як частину застосунку | **«Канал даних»** — самостійний вихід; контракт для майбутнього клієнта |
| 2 | Вимога перевести застосунок на новий контракт + спільний приймальний тест (B2) | Вилучено; сумісність із клієнтом — окремий майбутній проєкт |
| 3 | Публікація фіда в репозиторій застосунку | Публікація у **власному** репозиторії паблішера (B1) |
| 4 | Cutover як окремий розділ, етап 6 і блокер B5 | «Перший запуск у наявних каналах» — операційна пам'ятка без блокера |
| 5 | Facebook «впроваджується після Telegram» | Facebook — рівноправний канал (етап 5, блокер B4) |
| 6 | Немає політики сумісності контракту | Додано §4.2: `schema_version`, deprecation 90 діб |
| 7 | Вимоги до інтерфейсу застосунку в критеріях приймання | Перенесено в «Вимоги до майбутнього клієнта (довідково)» |
| 8 | Стан сховища — відкритий вибір (B3) | Вирішено: приватний git-репозиторій стану |

---
