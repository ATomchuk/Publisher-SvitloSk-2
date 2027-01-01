# Publisher-SvitloSk-2

Автоматизований паблішер **SvitloSk**: читає готові перевірені дані парсера
[Parser-SvitloSk-2](https://github.com/ATomchuk/Parser-SvitloSk-2) і публікує
інформацію про аварійні та планові відключення електроенергії, а також графік
погодинних відключень (ГПВ) для Старокостянтинівської міської територіальної
громади. Сам дані не збирає — лише перевіряє контракт джерела (схеми, канонічний
SHA-256, статуси, дати) і працює **fail-closed**: за сумнівних даних матеріали
заморожуються, а не маскуються під «відключень немає».

## Виходи

| Вихід | Що публікується |
|---|---|
| **Telegram** | Журнал доби (актуальний стан протягом доби, повний історичний запис після закриття), прогнозний набір на завтра після 12:00, службовий статус-пост |
| **Facebook** | Чотири матеріали без статус-поста: денний пост, прогнозний пост, дві каруселі ГПВ |
| **Канал даних** | Публічні `daily.json` і `meta.json` на гілці `feed` (GitHub Pages) — живий стан і прогноз для майбутнього клієнта |
| **Канал дисплея** | Публічні `data/display/today.json` і `data/display/tomorrow.json` (`display` 1.0) на гілці `feed` для компактного табло `3strichkiDisplej` v0.5 |

Окремі автономні модулі (не нові канали, публікують у Telegram і Facebook):
`stats_digest` (тижневі й місячні дайджести, `stats-digest.yml`) і
`subqueue_changes` (текстові повідомлення про масові зміни підчерг,
`subqueue-changes.yml`).

## Стан

Першу версію запущено наживо 13.12.2026; Facebook увімкнено після перевірки
доступів. Тригери: подія від парсера після коміту даних, страхувальний розклад
GitHub, зовнішній cron-job.org (Publisher щогодини о :05, Watchdog о :00/:30) і
ручний запуск; памʼять і фід живуть у гілках `state` і `feed` цього
репозиторію. Сповіщення адміністратору, сторож свіжості й email-сповіщення
cron-job.org про збої та відновлення — див. документацію.

## Документація

**Нормативна документація — у [`docs/`](docs/README.md).** Починати тут:

- [`docs/README.md`](docs/README.md) — індекс, правила, карта каталогу
- [`docs/00-roadmap.md`](docs/00-roadmap.md) — план робіт, поточний стан, наступні дії
- [`docs/01-product/vision.md`](docs/01-product/vision.md) — призначення й межі
- [`docs/01-product/day-journal.md`](docs/01-product/day-journal.md) — модель журналу доби
- [`docs/03-operations/runbook.md`](docs/03-operations/runbook.md) — дії оператора
- [`docs/05-decisions/README.md`](docs/05-decisions/README.md) — журнал рішень (ADR)

Кореневий `CHANGELOG.md`, `ТЗ_…` і `DESIGN_PACKAGE_…` перенесені в `docs/`
(історія — [`docs/07-history/changelog.md`](docs/07-history/changelog.md));
машинні схеми живуть лише в [`schemas/`](schemas/).

## Середовище й перевірки

```bash
uv sync --frozen --extra dev
uv run python tools/doc_contract.py     # контракт документації
uv run python tools/check_docs.py       # контракт машинного пакета
uv run python tools/term_lint.py        # реєстр термінів
uv run pytest                           # тести
```

## Структура репозиторію

```text
docs/            нормативна документація (див. docs/README.md)
src/publisher/   код паблішера
tests/           автоматичні тести
schemas/         машинні схеми: власні + знімок схем парсера
design/          нормативний дизайн-пакет (design.json, assets/, fonts/, golden/)
fixtures/        знімок даних парсера й синтетичні крайові випадки
terminology/     реєстр термінів uk/en і правила найменування
tools/           інструменти перевірки й обслуговування (довідник — docs/04-reference/tools.md)
moderation-worker/ бот-модератор коментарів (Cloudflare Worker)
messages/        каталог видимих текстів продукту (uk)
.github/         воркфлоу CI, паблішера, сторожа, drift-чеку, дайджестів, змін підчерг і Facebook
temp/            інструкції для власника (не нормативні)
```

## Безпека

Секрети **ніколи** не зберігаються в репозиторії: токени Telegram і Meta,
`chat_id`, `page_id` передаються через змінні середовища / GitHub Secrets.
Гілки `state` і `feed` пише службовий `GITHUB_TOKEN` із `contents: write`, а не
окремий секрет. Перелік змінних —
[`docs/04-reference/configuration.md`](docs/04-reference/configuration.md).

## Пов'язані проєкти

- [Parser-SvitloSk-2](https://github.com/ATomchuk/Parser-SvitloSk-2) — парсер,
  джерело даних (гілка `data`); паблішер залежить лише від його публічного
  контракту, а не від внутрішнього коду.

## Ліцензія

Ліцензію для коду ще не обрано — усі права захищено за замовчуванням.
Шрифти Roboto та Open Sans розповсюджуються за SIL Open Font License 1.1
(файли в `design/fonts/licenses/`).
