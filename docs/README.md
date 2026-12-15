# Документація Publisher-SvitloSk-2

Це єдиний дім документації проєкту. Нормативні твердження живуть лише тут; код,
схеми й дизайн-пакет є машинним джерелом істини, на яке ці сторінки посилаються.

> **Статус документації:** каркас (крок 1). Частина сторінок описує **цільову**
> поведінку, яка ще не реалізована в коді; такі сторінки мають статус `decided`
> або `planned` і посилання на ADR. Чинна поведінка коду описана в кореневих
> документах до їх перенесення в цей каталог.

## Як читати

| Роль | Що читати в якому порядку |
|---|---|
| **Замовник / оператор** | [vision](01-product/vision.md) → [channels](01-product/channels.md) → [day-journal](01-product/day-journal.md) → [runbook](03-operations/runbook.md) |
| **Розробник / агент** | [vision](01-product/vision.md) → [day-journal](01-product/day-journal.md) → [material-keys](02-spec/material-keys.md) → [material-states](02-spec/material-states.md) → [verification](02-spec/verification.md) → решта специфікацій |
| **Той, хто реплікує проєкт на іншу громаду** | [vision](01-product/vision.md) → [channels](01-product/channels.md) → [runbook](03-operations/runbook.md) |

## Правила

1. **Одна норма — одне місце.** Інші сторінки посилаються на неї, а не переказують.
2. **Жодних чисел у прозі.** Версії дизайну, розміри полотен, ліміти, хеші й
   переліки матеріалів живуть у машинних джерелах (`design/design.json`,
   `design/MANIFEST.sha256`, `design/golden/fixtures/render-params.json`, схеми,
   реєстри `docs/_data/`) і зʼявляються в документації лише як згенеровані
   сторінки каталогу `04-reference/generated/`.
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

| Сторінка | Що містить |
|---|---|
| [00-glossary](00-glossary.md) | Глосарій: офіційні терміни, статуси реєстру, запропоновані нові терміни |
| [01-product/vision](01-product/vision.md) | Навіщо існує паблішер, для кого, межі обсягу, вимоги до реплікації |
| [01-product/channels](01-product/channels.md) | Виходи: Telegram, Facebook, канал даних, (запланований) тижневий дайджест |
| [01-product/day-journal](01-product/day-journal.md) | Модель журналу доби: фази, закриття доби, прогнозний набір, накопичення подій |
| [02-spec/material-keys](02-spec/material-keys.md) | Таблиця ключів матеріалів, ролі, правила стабільності |
| [02-spec/material-states](02-spec/material-states.md) | Діаграма станів матеріалу, переходи, правила редагування й видалення |
| [02-spec/verification](02-spec/verification.md) | Політика перевірок: матриця «вимога → тест», статуси покриття |
| [03-operations/runbook](03-operations/runbook.md) | Що робити оператору: запуски, аварії, відновлення, перемикання каналів |
| [04-reference/generated/requirements-matrix](04-reference/generated/requirements-matrix.md) | Згенерована матриця вимог і покриття (не редагувати) |
| [04-reference/generated/invariants](04-reference/generated/invariants.md) | Згенерований перелік інваріантів (не редагувати) |
| [05-decisions/README](05-decisions/README.md) | Процес ухвалення рішень і шаблон ADR |
| [terminology](terminology.md) | Згенерований довідник термінів (не редагувати) |
| [00-roadmap](00-roadmap.md) | План кроків, поточний стан і точка продовження після перерви |
| [07-history/worklog](07-history/worklog.md) | Журнал виконаних кроків із датами й перевірками |
| [07-history/audit-2026-12-15](07-history/audit-2026-12-15.md) | Знімок аудиту коду й документації перед реорганізацією |

### Заплановані сторінки (ще не створені)

Переносяться з кореня в наступних кроках і поки не існують як файли:
`02-spec/source-contract`, `02-spec/telegram`, `02-spec/facebook`,
`02-spec/data-feed`, `02-spec/state`, `02-spec/invariants`, `03-operations/modes-and-flags`,
`03-operations/recovery`, `03-operations/monitoring`, `03-operations/new-community`,
`04-reference/cli`, `04-reference/configuration`, `04-reference/tools`,
`06-design/design-package`, `06-design/render-and-golden`, `07-history/changelog`,
двомовне дзеркало `docs/en/`.

## Перевірки

```bash
uv run python tools/doc_contract.py           # перевірити документацію
uv run python tools/doc_contract.py --write   # перегенерувати 04-reference/generated/
uv run python tools/check_docs.py             # чинний контракт пакета (legacy, до кроку 2)
uv run python tools/term_lint.py              # реєстр термінів
uv run python tools/term_render.py --check    # довідник термінів актуальний
```

`doc_contract.py` перевіряє: розвʼязність усіх посилань і анкорів (включно з
кириличними іменами), унікальність і розвʼязність ID (`REQ`, `INV`, `ADR`,
`term.`), обовʼязкові поля реєстрів `_data/`, формат ADR, наявність блоку
статусу на нормативних сторінках, відсутність заборонених синонімів, свіжість
згенерованих сторінок і відсутність «сирітських» сторінок (кожна сторінка є в
цій карті).

## Історія

Історія змін документації та коду — у `07-history/changelog.md` після перенесення
кореневого `CHANGELOG.md`. Рішення, ухвалені до створення цього каталогу,
зафіксовані окремими ADR у `05-decisions/` з датами оригінальних рішень.
Виконані кроки — у [журналі робіт](07-history/worklog.md), поточний стан і
наступні дії — у [плані](00-roadmap.md).
