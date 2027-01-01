# Автопости про масові зміни підчерг (`subqueue-changes`)

> **Статус:** `implemented` · **Реалізовано:** верифікація `subqueues/changes`, журнал `subqueue-changes-state.json`, текстові пости Telegram/Facebook, bootstrap-відсікання, CLI `subqueue-changes` і воркфлоу `subqueue-changes.yml` (2027-01-01) · **ADR:** ADR-0007, ADR-0008 · **Оновлено:** 2027-01-01

Окремий легкий модуль `subqueue_changes` публікує текстові повідомлення в
**Telegram** і **Facebook**, коли обленерго масово змінює підчерги адрес у
довіднику парсера (`data/subqueues/changes.json`, `summary.mass_changes`).
Модуль не входить у щоденний журнал доби, не потребує Playwright і не впливає
на `state.json`, `daily.json` або `data/display/`.

## 1. Джерело й перевірка контракту (`REQ-SRC-009`)

- Модуль: `src/publisher/subqueue_changes_source.py` (`SubqueueChangesSource`).
- Контракт: вендорена схема `schemas/parser/subqueue-changes.schema.json`
  (лок у `schemas/parser/CONTRACT.lock.yml`, 9 схем, `data_contract.major == 1`).
- Перевірка (fail-closed): маніфест (схема + `data_contract.major`), наявність
  ключа `subqueues/changes`, точний шлях `data/subqueues/changes.json`, схема
  payload, нормалізований статус і канонічний SHA-256.
- Статус `waiting` — тихий пропуск без алерту; `stale`/`canceled`/`error` або
  помилка цілісності — відмова публікації, дедуплікований адмін-алерт і код 1.

## 2. Формат постів і правила тексту (`REQ-OPS-011`)

- Обидва канали — **лише текст** (без графіки): Telegram (HTML, ліміт 4096
  видимих UTF-16 символів) і Facebook (plain text, `create_post(message, [])`).
- Усі шаблони зберігаються в `messages/uk.yml` (`subqueue_changes.*`, ADR-0007).
- У межах однієї хвилі `reference_version` усі неопубліковані групи
  обʼєднуються в один пост, відсортовані за `(-changed_count, settlement)`.
- Повні перенесення населеного пункту (`changed_count >= total_addresses`):
  `• с. Вербородинці (увесь н.п., 96/96): 2.1 → 3.1`.
- Часткові перенесення (наприклад, одна вулиця у місті): вулиці витягуються з
  `items[]` (до 5 вулиць за `(-count, street)`, решта — `та ще N вул.`):
  `• м. Старокостянтинів (вул. Старомлинська — 49 адр.): 6.2 → 5.2`.
  Якщо в `items[]` немає відповідних записів — `changed/total адр.` або `changed адр.`.
- Перевищення ліміту символів обрізається службовим рядком `… та ще N змін`.

## 3. Дедуплікація, стан і bootstrap-відсікання

- **Журнал:** `subqueue-changes-state.json` на гілці `state`
  (схема `schemas/SUBQUEUE_CHANGES_STATE_v1.schema.json`). Пошкоджений або
  невалідний файл → `StateCorrupt`, fail-closed і адмін-алерт.
- **Ключ дедуплікації:** канонічний ключ групи
  `reference_version|settlement_id|sorted(old)>sorted(new)` у `item_keys`, а
  **не** SHA-256 файла `changes.json` (він змінюється через 30-денне вікно й
  сторонні події `added`/`removed`).
- **Bootstrap cutoff:** `DEFAULT_MIN_REFERENCE_VERSION = "2027-01-01"` — грудневі
  хвилі 2026 року у 30-денному вікні автоматично пропускаються (`skipped_bootstrap_versions`).
  Ручний обхід — `--reference-version YYYY-MM-DD` або `--force` або
  `--min-reference-version ""`.
- **Повтор каналу й write-ahead intent:** кожен пакет зберігає точні тексти
  `messages.{telegram,facebook}`. Перед кожним створенням поста атомарно
  записується `in_flight`; таймаут/обрив переводить канал у `unknown_outcome`
  без автоповтору; явна помилка API лишає канал `null`, і наступний запуск
  повторює лише незавершений канал.

## 4. CLI і GitHub Actions

```bash
uv run python -m publisher.cli subqueue-changes \
  [--dry-run] [--force] [--reference-version YYYY-MM-DD] \
  [--min-reference-version YYYY-MM-DD] [--fixtures DIR] \
  [--state-dir state-data] [--report-out FILE]
```

- Воркфлоу: `.github/workflows/subqueue-changes.yml`.
- Тригери: `workflow_dispatch` (`dry_run`, `force`, `reference_version`) —
  основний тригер від `Parser-SvitloSk-2/.github/workflows/subqueues-sync.yml`
  (`224a9501`: викликає воркфлоу лише при `changes_pushed == 'true'`, тобто
  коли змінився `data/subqueues/changes.json`, з тілом `{"ref":"main"}` без
  `mode`); резервний `schedule` — `10 4,13 * * *` (UTC, ~22 хв після синхронізації парсера).
- `concurrency: publisher-main`; комітить лише `subqueue-changes-state.json` і
  `subqueue-changes-report.json` на гілку `state`.

## 5. Вимоги

- `REQ-SRC-009` — верифікація `subqueues/changes` через маніфест і вендорену схему.
- `REQ-OPS-011` — автопости в Telegram/Facebook, дедуплікація, стан, bootstrap-фільтр і воркфлоу.
