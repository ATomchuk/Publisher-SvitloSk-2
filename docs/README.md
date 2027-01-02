# Документація Publisher-SvitloSk-2

Це єдиний дім документації проєкту. Нормативні твердження живуть лише тут; код,
схеми й дизайн-пакет є машинним джерелом істини, на яке ці сторінки посилаються.

> **Статус документації:** нормативна (крок 2 завершено). Сторінки, що описують
> уже реалізовану поведінку, мають статус `implemented`; цільову (ухвалену, але
> ще не реалізовану) — `decided` із посиланням на ADR.

## Як читати

| Роль | Що читати в якому порядку |
|---|---|
| **Замовник / оператор** | [vision](01-product/vision.md) → [channels](01-product/channels.md) → [day-journal](01-product/day-journal.md) → [runbook](03-operations/runbook.md) → [monitoring](03-operations/monitoring.md) |
| **Розробник / агент** | [vision](01-product/vision.md) → [day-journal](01-product/day-journal.md) → [material-keys](02-spec/material-keys.md) → [material-states](02-spec/material-states.md) → [source-contract](02-spec/source-contract.md) → [data-feed](02-spec/data-feed.md) → [telegram](02-spec/telegram.md) / [facebook](02-spec/facebook.md) → [territories](02-spec/territories.md) → [state](02-spec/state.md) → [verification](02-spec/verification.md) |
| **Той, хто реплікує проєкт на іншу громаду** | [vision](01-product/vision.md) → [channels](01-product/channels.md) → [new-community](03-operations/new-community.md) → [runbook](03-operations/runbook.md) |
| **Хто відновлює після збою** | [recovery](03-operations/recovery.md) → [runbook](03-operations/runbook.md) → [monitoring](03-operations/monitoring.md) |

## Правила

1. **Одна норма — одне місце.** Інші сторінки посилаються на неї, а не переказують.
2. **Машинні факти не переписуються.** Версія дизайну, хеші, розміри полотен і
   переліки матеріалів живуть у `design/design.json`, `design/MANIFEST.sha256`,
   `design/golden/fixtures/render-params.json`, схемах і реєстрах `docs/_data/` і
   зʼявляються в документації лише як згенеровані сторінки
   `04-reference/generated/`. Нормативні ліміти платформ (довжина тексту, вікно
   видалення, таймаути) можуть бути в прозі, якщо вони не дублюють `design.json`.
3. **Кожне твердження має статус.** Сторінки `01-product/`, `02-spec/`,
   `03-operations/`, `06-design/` починаються блоком статусу:
   `planned` (ще не вирішено), `decided` (рішення є, коду ще немає),
   `implemented` (збігається з кодом), `deprecated` (виводиться з ужитку).
4. **Кожна вимога має ID** (`REQ-<домен>-<номер>`) і запис у
   [реєстрі вимог](_data/requirements.yml). Вимога зі статусом `implemented`
   посилається на тести; матриця генерується, а не пишеться руками.
5. **Кожен інваріант має ID** (`INV-<домен>-<номер>`) і запис у
   [реєстрі інваріантів](_data/invariants.yml).
6. **Рішення — окремим ADR** у [каталозі рішень](05-decisions/README.md). Норма
   посилається на ADR, а не на «рішення власника від <дата>».
7. **Терміни — лише з реєстру.** Офіційні терміни — `terminology/terms.yaml`,
   людський довідник — [terminology.md](terminology.md) (генерується).
   Заборонені синоніми — у [naming.yml](_data/naming.yml).

## Карта каталогу

### Продукт і модель

| Сторінка | Що містить |
|---|---|
| [00-glossary](00-glossary.md) | Глосарій: офіційні терміни, звʼязок із реєстром |
| [01-product/vision](01-product/vision.md) | Навіщо існує паблішер, для кого, межі обсягу, вимоги до реплікації |
| [01-product/channels](01-product/channels.md) | Виходи: Telegram, Facebook, канал даних, канал дисплея; статистичні дайджести — модуль `stats_digest` у наявних каналах |
| [01-product/day-journal](01-product/day-journal.md) | Журнал доби: фази, закриття доби, прогнозний набір, журнал подій |

### Специфікація

| Сторінка | Що містить |
|---|---|
| [02-spec/source-contract](02-spec/source-contract.md) | Контракт із парсером: маніфест, канонічний SHA-256, статуси, fail-closed |
| [02-spec/parser-changes](02-spec/parser-changes.md) | Що реалізовано в парсері за контрактом: `data_contract`, нічні події, порядок сумісного оновлення |
| [02-spec/territories](02-spec/territories.md) | Території, сортування, групування, стани подій, адреси особливого статусу |
| [02-spec/telegram](02-spec/telegram.md) | Канал Telegram: розмітка, ліміти, шаблони, правки, видалення, статус-пост, модератор |
| [02-spec/facebook](02-spec/facebook.md) | Канал Facebook: матеріали, Graph API, тексти, життєвий цикл |
| [02-spec/data-feed](02-spec/data-feed.md) | Канал даних: контракт v1 і поточний v2 із heartbeat, свіжість |
| [02-spec/display-channel](02-spec/display-channel.md) | Канал дисплея: `data/display/today.json` і `tomorrow.json` формату `display` 1.0 для `3strichkiDisplej` v0.5 |
| [02-spec/subqueue-changes](02-spec/subqueue-changes.md) | Автопости про масові зміни підчерг у Telegram і Facebook (`subqueues/changes.json`, `subqueue-changes-state.json`) |
| [02-spec/stats-digest-plan](02-spec/stats-digest-plan.md) | Нормативна специфікація модуля `stats_digest`: readiness-контракт парсера, тижневий і місячний випуски, політика після публікації, CLI, журнал, workflow |
| [02-spec/parser-stats-changes](02-spec/parser-stats-changes.md) | Що реалізовано в Parser-SvitloSk-2 для дайджестів: `stats_readiness`, ревізії тижневих архівів, monthly draft/showcase/grace, retention, `--month` |
| [02-spec/material-keys](02-spec/material-keys.md) | Ключі матеріалів, ролі, правила стабільності |
| [02-spec/material-states](02-spec/material-states.md) | Стани матеріалу, діаграма переходів, правила редагування й видалення |
| [02-spec/state](02-spec/state.md) | Памʼять станів, `digest-state.json` і звіт запуску: поля, атомарність, retention |
| [02-spec/verification](02-spec/verification.md) | Політика перевірок і матриця «вимога → тест» |

### Операції

| Сторінка | Що містить |
|---|---|
| [03-operations/runbook](03-operations/runbook.md) | Що робити оператору: тригери, алерти, типові процедури |
| [03-operations/modes-and-flags](03-operations/modes-and-flags.md) | Режими CLI, прапорці, правила запуску |
| [03-operations/recovery](03-operations/recovery.md) | Відновлення після збоїв: симптом → дія → перевірка |
| [03-operations/monitoring](03-operations/monitoring.md) | Алерти, сторож свіжості, регулярні перевірки |
| [03-operations/new-community](03-operations/new-community.md) | Запуск паблішера для іншої громади |

### Довідники

| Сторінка | Що містить |
|---|---|
| [04-reference/cli](04-reference/cli.md) | Синтаксис, команди, приклади, коди виходу |
| [04-reference/configuration](04-reference/configuration.md) | Змінні середовища, секрети, гілки, числові параметри |
| [04-reference/tools](04-reference/tools.md) | Довідник інструментів `tools/` |
| [04-reference/messages](04-reference/messages.md) | Каталог повідомлень продукту й правила перекладу (ADR-0007) |
| [04-reference/generated/requirements-matrix](04-reference/generated/requirements-matrix.md) | Згенерована матриця вимог і покриття (не редагувати) |
| [04-reference/generated/invariants](04-reference/generated/invariants.md) | Згенерований перелік інваріантів (не редагувати) |

### Рішення, дизайн, історія

| Сторінка | Що містить |
|---|---|
| [05-decisions/README](05-decisions/README.md) | Процес ухвалення рішень і шаблон ADR |
| [06-design/design-package](06-design/design-package.md) | Нормативний дизайн-пакет: геометрія, шрифти, палітра, еталони |
| [07-history/changelog](07-history/changelog.md) | Історія змін документації, дизайну й коду |
| [07-history/worklog](07-history/worklog.md) | Журнал виконаних кроків із датами й перевірками |
| [07-history/audit-2026-12-15](07-history/audit-2026-12-15.md) | Знімок аудиту коду й документації перед реорганізацією |
| [07-history/audit-2026-12-20](07-history/audit-2026-12-20.md) | Аудит реалізації 2026-12-20: відкриті пункти, виправлене й відкладене |
| [07-history/full-spec-2.0-archive](07-history/full-spec-2.0-archive.md) | Архів повної редакції ТЗ 2.0 (не норма; довідка для другої фази) |
| [00-roadmap](00-roadmap.md) | План кроків, поточний стан, наступні дії |
| [terminology](terminology.md) | Згенерований довідник термінів (не редагувати) |

### Статистичні дайджести

Тижневий і місячний статистичні дайджести **реалізовано й працюють наживо**:
опубліковано `2026-W51` (23.12), `2026-W52` (28.12, 4-карткова серія/карусель)
і `2026-12` (01.01, старий однопостовий формат). Із `2027-01-02` обидва види
випусків використовують 4-постову серію Telegram (`THEME_DARK_TG`) і
4-карткову карусель Facebook `1440×1440` (`THEME_LIGHT_FB`); перший місячний
випуск у новому форматі — `2027-01` (01.02.2027). Деталі —
[stats-digest-plan](02-spec/stats-digest-plan.md).

### Відкладені напрями (рішення власника 2026-12-18)

- `docs/en/` — двомовне дзеркало; переклад відкладено (ADR-0007).
- Запуск на іншу громаду — відкладено; довідка лишається в [new-community](03-operations/new-community.md).

## Перевірки

```bash
uv run python tools/doc_contract.py           # контракт документації
uv run python tools/doc_contract.py --write   # перегенерувати 04-reference/generated/
uv run python tools/check_docs.py             # контракт машинного пакета
uv run python tools/term_lint.py              # реєстр термінів
uv run python tools/term_render.py --check    # довідник термінів актуальний
```

`doc_contract.py` перевіряє: розвʼязність усіх посилань і анкорів (включно з
кириличними іменами), унікальність і розвʼязність ID (`REQ`, `INV`, `ADR`,
`term.`), обовʼязкові поля реєстрів `_data/`, формат ADR, наявність блоку
статусу на нормативних сторінках, відсутність заборонених синонімів, свіжість
згенерованих сторінок, відсутність «сирітських» сторінок і трасування
«вимога/інваріант → тест».

## Історія

Історія змін — [07-history/changelog](07-history/changelog.md); виконані кроки —
[журнал робіт](07-history/worklog.md); поточний стан і наступні дії —
[план](00-roadmap.md).
