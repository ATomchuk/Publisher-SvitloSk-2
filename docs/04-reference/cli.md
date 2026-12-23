# Довідник командного рядка

> **Статус:** `implemented` · **Реалізовано:** синтаксис, приклади, коди виходу; підкоманда `stats-digest` — 2026-12-22 · **ADR:** ADR-0001 · **Оновлено:** 2026-12-23

Синтаксис і приклади викликів. **Семантика режимів, прапорців і кодів виходу —
в [modes-and-flags](../03-operations/modes-and-flags.md)** (одна норма — одне
місце); змінні середовища — у [configuration](configuration.md); операторські
процедури — у [runbook](../03-operations/runbook.md); специфікація дайджестів —
[stats-digest-plan](../02-spec/stats-digest-plan.md).

## 1. Синтаксис

```bash
uv run python -m publisher.cli <режим> [опції]
uv run python -m publisher.cli state dump [--state-dir <каталог>]
uv run python -m publisher.cli stats-digest [опції]   # тижневий/місячний дайджест
uv run python -m publisher.cli status        # заглушка, код виходу 2
```

Режим обовʼязковий; перелік фіксований (`REQ-OPS-001`). Опції приймають лише
робочі режими; заглушки їх не мають. `stats-digest` — окрема підкоманда з
власним набором прапорців (§2.1), а не режим щоденного паблішера.

## 2. Приклади

```bash
# локальна перевірка на фікстурах: без мережі й публікацій
uv run python -m publisher.cli dry-run --fixtures fixtures --date 2026-12-11 \
  --state-dir tmp/state --report-out tmp/report.json

# бойовий запуск — так само викликає воркфлоу
uv run python -m publisher.cli full --state-dir ../state_branch \
  --feed-dir ../feed_branch --report-out ../state_branch/run-report.json

# перестворити журнал доби в нормативному порядку
uv run python -m publisher.cli full --rebuild-day --state-dir ../state_branch \
  --feed-dir ../feed_branch --report-out ../state_branch/run-report.json

# лише канал даних; окремо — перегляд памʼяті
uv run python -m publisher.cli feed-only --state-dir ../state_branch --feed-dir ../feed_branch
uv run python -m publisher.cli state dump --state-dir ../state_branch
```

### 2.1. Статистичні дайджести

```bash
# dry-run: перевірити гейт, відрендерити картку, нічого не публікувати/писати
uv run python -m publisher.cli stats-digest --kind auto --dry-run \
  --state-dir ../state_branch --report-out ../stats-digest-report.json \
  --image-out ../digest-preview.png

# ручний тижневий випуск за конкретний період (поза вікном — із --force)
uv run python -m publisher.cli stats-digest --kind weekly --period 2026-W51 \
  --force --state-dir ../state_branch

# явний перепублік зміненого джерела новим постом
uv run python -m publisher.cli stats-digest --kind weekly --period 2026-W51 \
  --replace --force --state-dir ../state_branch

# локально на фікстурах W51, без мережі
uv run python -m publisher.cli stats-digest --kind weekly --period 2026-W51 \
  --dry-run --fixtures tests/fixtures/digest --state-dir tmp/digest-state \
  --report-out tmp/digest-report.json --image-out tmp/digest-preview.png
```

| Прапорець | Типове | Що робить |
|---|---|---|
| `--kind` | `auto` | `auto` \| `weekly` \| `monthly`; `auto` визначає очікувані періоди за вікном `Europe/Kyiv` |
| `--period` | — | ручний період `YYYY-WNN` / `YYYY-MM`; вид визначається з формату |
| `--dry-run` | вимк. | перевірити й відрендерити без публікації, запису стану й алертів; обходить лише вікно |
| `--force` | вимк. | обійти часове вікно (гейт і журнал не обходяться) |
| `--replace` | вимк. | явно перепублікувати змінене джерело новим постом; старі id зберігаються |
| `--state-dir` | `state-data` | каталог зі `digest-state.json`; у живому запуску туди ж типово пишеться `stats-digest-report.json` |
| `--fixtures` | — | каталог із `manifest.json` і `archive-stats-<kind>-<period>.json` замість мережі |
| `--report-out` | — | шлях звіту; у `dry-run` звіт пишеться лише за явно заданим шляхом |
| `--image-out` | — | `.png` — один файл (кілька елементів → суфікс `-<kind>-<period>`), інше — каталог; працює і в `dry-run` |
| `--monthly-start-period` | `2026-12` | bootstrap-поріг для `auto`: очікувані місяці до нього пропускаються (`skipped_before_bootstrap`) без fetch/алерту; порожнє значення вимикає фільтр; явний `--period`/`--kind monthly` не фільтрується |

Прапорців `--date`/`--now` чи окремого grace-прапорця в `stats-digest` немає:
час береться з `Europe/Kyiv` на момент запуску, `monthly_grace_days` у CLI
типово `7` (перекривається лише Python API); `monthly_start_period` типово
`2026-12` — перший місяць, який очікує `auto` (перекривається
`--monthly-start-period`). Деталі семантики —
[modes-and-flags §6](../03-operations/modes-and-flags.md#6-режим-stats-digest).

У GitHub Actions те саме задається входами `mode`, `force`, `rebuild_day`,
`rebuild_forecast`. Вхід `mode` має додаткове значення `auto` (типове), якого
немає в CLI: воркфлоу перетворює його на `full`. `dry-run` пише звіт у
тимчасовий файл і нічого не комітить.

## 3. Що вмикається змінними середовища

Клієнти створюються зі змінних, а не з прапорів, тому той самий виклик локально
й у GitHub Actions поводиться по-різному: без налаштованого клієнта канал
**тихо** пропускається, а запуск завершується `ok`. Перед висновком «опубліковано»
перевіряйте блок `config` у звіті. Повна таблиця змінних —
[configuration](configuration.md).

## 4. Коди виходу

| Код | Коли |
|---|---|
| 0 | запуск `ok` або `partial`; `state dump` успішний; `stats-digest` — `ok`, `waiting_for_complete_month`, `skipped`, `dry_run` |
| 1 | `result: failed`, очікувана помилка (`PublisherError`), нечитабельна памʼять; `stats-digest` — `blocked` або `failed` (зокрема пошкоджений `digest-state.json`, часткова публікація/`unknown_outcome`, невалідний `--period`) |
| 2 | заглушка режиму або помилка розбору аргументів |
| 3 | інший запуск тримає файл-лок `run.lock.json` у каталозі стану (лише щоденні живі режими; `stats-digest` файл-лок не бере) |

`partial` у щоденних режимах навмисно повертає 0: сигнал про неповноту — у
звіті й алерті, не в коді. У `stats-digest` часткова публікація каналу або
`unknown_outcome` дає `result: failed` і код 1.

## 5. Типові помилки

1. **`--state-dir` за замовчуванням** — `state-data` у поточному каталозі: забули
   опцію в бойовому виклику — стан запишеться не туди, звідки його читає воркфлоу.
2. **`--date` у бойовому запуску** — підміняє «сьогодні», тому прогноз і закриття
   доби поїдуть; лише для локальних перевірок.
3. **`--fixtures` разом із живими токенами** — дані з фікстур, а публікація
   справжня: отримаєте пости за минулу дату.
4. **Немає `--report-out`** — не буде окремого `run-report.json`, і розбирати збій
   доведеться за рядком у `reports/<дата>.jsonl` (він дописується для всіх
   живих режимів; у `dry-run` звіту на диску справді немає).
5. **Два запуски одночасно** — у живих режимах паблішер бере файл-лок
   `run.lock.json` у каталозі стану (TTL 30 хв, `--lock-ttl-minutes`): другий
   запуск завершується кодом 3; серіалізацію додатково дає `concurrency`
   GitHub Actions.
6. **Заглушки** — `event`, `fallback`, `rollover`, `graphic-only`, `status`
   повертають 2 і нічого не роблять.
7. **`stats-digest` без `--state-dir`** — журнал читатиметься з `state-data` у
   поточному каталозі: у живому запуску вказуйте робочу копію гілки `state`,
   інакше `digest-state.json` не знайдеться і буде створено порожній журнал
   (ризик дубля вже опублікованого випуску).
8. **`stats-digest --dry-run` без `--report-out`** — звіт не пишеться взагалі
   (типовий `stats-digest-report.json` не створюється); у workflow `dry-run`
   передає `--report-out` явно.
9. **`stats-digest --period` для старого періоду** — поза вікном дає
   `skipped_outside_window`; для ручного запуску потрібен `--force` (або
   `--dry-run` для перевірки). `--force` не обходить гейт якості.

## 6. Вимоги

- `REQ-OPS-001` — фіксований перелік режимів і поведінка заглушок.
- `REQ-OPS-005` — стабільні коди виходу.
- `REQ-OPS-009` — файл-лок запуску й код виходу 3.
- `REQ-STATS-003` — єдиний pipeline/CLI `stats-digest` і коди його виходу.
