# Канал дисплея: `data/display/today.json` і `tomorrow.json`

> **Статус:** `implemented` · **Реалізовано:** `today.json` і `tomorrow.json` формату `display` 1.0 на гілці `feed` (2026-12-30) · **ADR:** ADR-0005 · **Оновлено:** 2026-12-30

Канал дисплея — четвертий вихід паблішера (див. [channels](../01-product/channels.md)).
Він формує два легкі JSON-файли формату `display` 1.0 спеціально для компактного
табло відключень **`3strichkiDisplej` (v0.5)**, що показує лише аварійні та планові
відключення на сьогодні й на завтра без проміжної обробки в браузері.

Канал працює поруч із [каналом даних `daily.json` + `meta.json`](data-feed.md) на
гілці `feed`: старі файли й сторож `feed_watchdog.py` не змінюються.

## 1. Файли й адреси

| Файл | Схема | Призначення |
|---|---|---|
| `data/display/today.json` | `DISPLAY_OUTAGES_v1.schema.json` | активні й майбутні події на поточну добу (`Europe/Kyiv`) |
| `data/display/tomorrow.json` | `DISPLAY_OUTAGES_v1.schema.json` | активні й майбутні події на наступну добу (`upcoming_preview` включено) |

Публічні базові адреси (після чергового запуску `publisher.yml`):

- Raw (основна, оновлюється одразу після коміту):
  `https://raw.githubusercontent.com/ATomchuk/Publisher-SvitloSk-2/feed/data/display/`
- GitHub Pages (резервна):
  `https://atomchuk.github.io/Publisher-SvitloSk-2/data/display/`

Обидва файли перезбираються в дешевій фазі `feed-only` (кожен запуск паблішера:
тригер парсера, погодинний розклад GitHub і зовнішній cron-job.org), тому
допустимий люфт ≤ 1 година виконується штатно.

## 2. Правила формування

1. **Тільки активні й майбутні події:** до файлів потрапляють лише події зі
   станом `active` або `upcoming`. Термінальні стани (`completed`, `restored`,
   `canceled`) відсіюються (`counts.completed` завжди `0`).
2. **Без обмеження 12:00 для завтра:** на відміну від Telegram, Facebook і
   `daily.json`, зріз `tomorrow.json` показує перевірені події одразу, щойно
   вони надходять від парсера.
3. **Канонічний порядок:** секції `administrative_center` → `starostynskyi_okrug`
   за українською абеткою; усередині секції — населені пункти за українською
   абеткою; усередині пункту — події за `(active → upcoming, emergency → planned, starts_at)`;
   вулиці — за `(-houses_count, назва)`. Номери будинків не передаються.
4. **Ознака частковості вулиці (`partial`, `total_houses`):** кожен елемент
   `streets[]` містить структуровані поля `partial: true | false | null` і
   `total_houses: int | null` за даними верифікованого довідника
   `subqueues/tree` парсера (пошук за назвою вулиці й `aliases`):
   - `partial: false` — усі житлові будинки вулиці з реєстру увійшли у відключення (`reg_houses ⊆ event_houses`) і статус адреси визначений;
   - `partial: true` — є непорожній список будинків, статус адреси визначений і хоча б один житловий будинок вулиці лишається поза відключенням;
   - `partial: null` — визначити неможливо (`houses: []`, `address_status` є `unverified_street` або `ambiguous_range`, вулиці немає в реєстрі або `subqueues/tree` недоступний/невалідний).
   Деградація мʼяка: помилка чи відсутність `subqueues/tree` не заморожує канал дисплея.
5. **Перехідні відключення:** `starts_at` і `ends_at` зберігаються повністю зі
   зміщенням `Europe/Kyiv` (не обрізаються до `00:00`/`24:00`), `is_overdue`
   копіюється з джерела, щоб дисплей коректно малював мітки доби (`[вчора]`).
6. **Ідемпотентність:** порівняння зі старим файлом ігнорує `generated_at` і
   `sources_checked_at`; за незмінного вмісту файл не переписується.
7. **Формат:** той самий, що й у [каналу даних](data-feed.md) — UTF-8 без BOM,
   відсортовані ключі, відступ 2 пробіли, LF, один завершальний перевід рядка.

## 3. Статуси й fail-closed

| Ситуація | Статус файлу / дія |
|---|---|
| Обидва набори категорій (`emergency` і `planned`) `usable` | `status: "ok"`, повний вміст |
| Обидва набори без помилки, хоча б один має `waiting` | `status: "waiting"`, тихий статус (без алерту); наявні валідні події включаються |
| Помилка/невалідність, а чинний файл уже за цю саму дату | файл **не перезаписується** (`frozen`), ключ `feed:display_today` / `feed:display_tomorrow` іде в `frozen_materials` |
| Помилка/невалідність після півночі (чинний файл за минулу дату) | пишеться `status: "stale"` із порожніми `sections` і новою датою + ключ у `frozen_materials` |
| Помилка/невалідність і файлу ще немає | пишеться `status: "error"` із порожніми `sections` + ключ у `frozen_materials` |
| Недоступний профіль громади | обидва файли заморожуються (`frozen`), `result` стає `partial` |

## 4. Сумісність із `3strichkiDisplej` v0.5

Формат збігається з контрактом `display` 1.0, який очікують `svitlosk-display.js`,
`live-source.js` і `serve.py` у `3strichkiDisplej` v0.5:

```powershell
python prototype/serve.py --upstream https://raw.githubusercontent.com/ATomchuk/Publisher-SvitloSk-2/feed/data/display/
```

Файл `summary.json` не формується: у `3strichkiDisplej` v0.5 він не використовується.

## 5. Вимоги та інваріанти

- `REQ-FEED-009` — канал дисплея публікує `data/display/today.json` і
  `data/display/tomorrow.json` (`display` 1.0, лише `active`/`upcoming`, без
  обмеження 12:00 для завтра) на гілці `feed` у дешевій фазі `feed-only` із
  fail-closed та ідемпотентністю.
- `INV-SRC-001` — за недостовірних даних джерела паблішер не публікує й не
  видаляє нічого (fail-closed).
- `INV-SRC-004` — ідентичність громади береться з профілю; без профілю канал
  не публікується.

Повні переліки — [матриця вимог](../04-reference/generated/requirements-matrix.md)
і [інваріанти](../04-reference/generated/invariants.md).
