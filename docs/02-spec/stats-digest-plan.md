# Статистичні дайджести (`stats_digest`)

> **Статус:** `implemented` · **Рішення:** ухвалено власником 2026-12-21 · **Оновлено:** 2027-01-02 · **Стан:** реалізовано 2026-12-22/23 + тижнева серія Telegram із 4 безрамкових темних постів (Варіант С2, `THEME_DARK_TG`, `data_contract 1.3`) реалізовано 2026-12-24 + тижнева карусель Facebook із 4 квадратних карток 1440×1440 (`THEME_LIGHT_FB`, «Швейцарська типографіка») і крос-канальні правки текстів реалізовано 2026-12-25 + нормалізація статусів серії, класифікація Facebook `create_post` і write-ahead `in_flight` реалізовано 2026-12-25/26 + **місячна 4-карткова серія Telegram (`THEME_DARK_TG`) і 4-карткова карусель Facebook 1440×1440 (`THEME_LIGHT_FB`) реалізовано 2027-01-02** (вмикається з `2027-01`)

Це нормативна специфікація **модуля статистичних дайджестів** у
`Publisher-SvitloSk-2`: тижневий і місячний випуски в наявних каналах Telegram і
Facebook. Історія рішень і етапів — у розділі [13](#13-стан-реалізації-й-що-лишається);
зміни на стороні парсера — у [parser-stats-changes](parser-stats-changes.md).

## 1. Мета, межі й терміни

### 1.1. Принципове рішення

Статистичний дайджест — **не новий канал доставки**, а новий **тип контенту**
(аналітичний продукт) і окремий модуль паблішера:

- **`stats` парсера** — модуль аналітики: рахує добові, тижневі й місячні
  показники, зберігає вітрини та архіви, відповідає за якість даних.
- **`stats_digest` паблішера** — модуль створення й публікації дайджестів:
  вибирає період, перевіряє статистику, рендерить картинку й тексти, публікує в
  Telegram і Facebook, веде журнал публікацій.
- **Канали доставки** залишаються три: Telegram, Facebook і канал даних.
  Дайджест використовує ті самі боти, сторінку й API, що й щоденні матеріали.

Термін «четвертий канал» із [ADR-0006](../05-decisions/ADR-0006-retention-and-weekly-channel.md)
більше не використовуємо. Замість нього: **статистичний дайджест**, **тижневий
випуск**, **місячний випуск**, **модуль `stats_digest`**.

### 1.2. Що входить

- щотижневий дайджест за завершений ISO-тиждень (Пн–Нд);
- щомісячний дайджест за завершений календарний місяць;
- тижневий і місячний дайджести: 4 окремі безрамкові картки `THEME_DARK_TG` у
  Telegram і 4 квадратні картки 1440×1440 `THEME_LIGHT_FB` у єдиній каруселі
  Facebook (стара спільна картка 1080×1350 лишається в коді для сумісності;
  уже опублікований однопостовий `2026-12` не переписується);
- різні підписи: короткий для Telegram, розширений для Facebook;
- суворий гейт якості, ідемпотентність і журнал публікацій;
- окремий workflow `stats-digest.yml` із ручним запуском і зовнішнім тригером
  за розкладом.

### 1.3. Що не входить

- щоденні статистичні інфографіки в соціальні мережі;
- новий Telegram-бот, нова сторінка Facebook або новий канал доставки;
- повторний розрахунок статистики в паблішері з `day_log`;
- зміна наявних щоденних матеріалів, журналу доби й каналу даних;
- публікація в соціальні мережі без проходження гейту якості;
- записи про дайджести в `state.json` (журнал дайджестів — окремий
  `digest-state.json`, див. §6).

## 2. Контракт із парсером

Деталі та парсерні тести — [parser-stats-changes](parser-stats-changes.md).
Тут — те, на що спирається Publisher.

### 2.1. Готовність періоду

- `src/core/stats_readiness.py`: `period_state(kind, payload)` → `"ok"` лише за
  повного календарного покриття (`covered_days == expected_days == календарна
  кількість діб`, `missing_days == []`, `combined.data_available is True`);
  частковий період — `"waiting"`. `period_ready(payload)` → `True` лише за
  `status == "ok"` **і** `period_state == "ok"`.
- `status` у `stats/weekly`, `stats/monthly` будується через `period_state`:
  повний період — `ok`, частковий — `waiting`.
- `status/stats.json.details` містить точні ключі `weekly_digest` і
  `monthly_digest`; кожен — обʼєкт `{period, covered_days, expected_days, ready,
  frozen, revision}` (для відсутнього архіву — `period` очікуваний, решта
  `null`, `ready: false`).

Publisher не вгадує готовність за `status` чи кількістю днів: гейт (§5) вимагає
`status == "ok"` і повного покриття; частковий payload зі `status: waiting`
блокується.

### 2.2. Стабільні ревізії архівів

- `revision` тижневого й місячного архіву починається з `1` і збільшується на
  1 лише за **семантичної** зміни payload (канонічний JSON без `generated_at`
  і `finalized_at`).
- Перезбирання з новими часовими мітками не переписує архів і не змінює
  `revision`.
- Заморожений архів (`period.recompute_frozen: true`) ніколи не переписується.

Для Publisher ключ ідемпотентності — **період**, а не хеш; `revision` і
`source_sha256` потрапляють у журнал публікацій, а їхня зміна після публікації
обробляється за §6.

### 2.3. Місячний життєвий цикл

- неповний місяць — чернетковий архів `archive/stats/monthly/YYYY-MM.json` зі
  `status: waiting`, `period.recompute_frozen: false`, без showcase;
- `stats/monthly.json` — лише для повного нефкорумпованого (замороженого)
  місяця;
- `retention.monthly_completion_grace_days` (типово `7`); deadline = перше
  число наступного місяця + grace days;
- до deadline `_stats_ready` приймає чернетку без showcase й перезбирає її,
  коли сирих днів побільшало; на/після deadline неповний місяць заморожується
  (`recompute_frozen: true`, `status: waiting`) без showcase, а новий частковий
  архів не створюється (bootstrap-tail guard);
- сирі архіви, телеметрія та знімки `subqueues` попереднього місяця захищені
  за часом до deadline незалежно від наявності чернетки;
- `run_daily_rollover.py --month YYYY-MM` — ручний backfill: для старіших
  місяців лише архів, для останнього завершеного може оновити showcase.

### 2.4. Маніфест і джерело Publisher

- Архіви `stats/weekly/<YYYY-WNN>` і `stats/monthly/<YYYY-MM>` є в
  `manifest.datasets` із канонічним SHA-256.
- [`stats_source.py`](../../src/publisher/stats_source.py) читає лише
  `stats/weekly`, `stats/monthly` і відповідні архіви; архів має пріоритет над
  вітриною; помилка цілісності не дає тихого fallback; `SourceClient.USED_KEYS`
  і щоденні набори не змінюються.
- Знімок схем — `schemas/parser/` (7 схем, включно зі `stats-weekly.schema.json`
  і `stats-monthly.schema.json`); `CONTRACT.lock.yml` фіксує `data_contract 1.3`
  і оновлений на `cbe755a` (2026-12-24; додано необовʼязкові
  `gpv.houses_by_subqueue` і `gpv.days[].hours_by_subqueue`, читання через
  `.get(...)` для сумісності із замороженими старими архівами).

## 3. Архітектура Publisher

```text
Parser-SvitloSk-2
  архіви -> stats -> stats/daily|weekly|monthly + archive (SHA у manifest)
                               |
                               | manifest + SHA-256
                               v
Publisher-SvitloSk-2
  stats_source -> validation -> quality gate -> period/window
       -> digest_state (ідемпотентність, post-publish)
       -> stats_digest_materials (текст із messages/uk.yml)
       -> graphics/stats_digest (4 картки THEME_DARK_TG для Telegram)
       -> graphics/stats_digest_facebook (4 картки 1440×1440 THEME_LIGHT_FB)
       -> stats_digest_apply -> Telegram / Facebook
       -> digest-state.json + stats-digest-report.json (гілка state)
```

| Компонент | Призначення | Стан |
|---|---|---|
| [`src/publisher/stats_source.py`](../../src/publisher/stats_source.py) | читання `manifest.json`, вітрин і архівів (`stats/weekly/<week>`, `stats/monthly/<month>`); перевірка шляху, схеми, періоду, статусу й SHA-256 | ✅ |
| [`src/publisher/stats_digest.py`](../../src/publisher/stats_digest.py) | очікуваний період, межі періоду, гейт якості (`evaluate_quality_gate`, `validate_stats_payload`, `GateDecision`) | ✅ |
| [`src/publisher/digest_state.py`](../../src/publisher/digest_state.py) | `digest-state.json`: читання/запис, валідація, `ensure_publication`, `find_publication`, `alerts_sent` | ✅ |
| `src/publisher/stats_digest_runner.py` | оркестрація: період, вікно/доганяння, гейт, тексти, картка, виклик apply, звіт, коди виходу | ✅ |
| `src/publisher/stats_digest_apply.py` | публікація в наявні клієнти, часткова публікація по каналах, `unknown_outcome`, `post_publish_changes`, `--replace` | ✅ |
| `src/publisher/stats_digest_materials.py` | підписи Telegram і Facebook із `messages/uk.yml`, українські числа | ✅ |
| [`src/publisher/graphics/stats_digest.py`](../../src/publisher/graphics/stats_digest.py) | 4 безрамкові картки `THEME_DARK_TG` для тижневої й місячної серії Telegram (плюс стара картка 1080×1350 для сумісності), Pillow | ✅ |
| [`src/publisher/graphics/stats_digest_facebook.py`](../../src/publisher/graphics/stats_digest_facebook.py) | 4 квадратні картки 1440×1440 `THEME_LIGHT_FB` («Швейцарська типографіка») для тижневої й місячної каруселей Facebook, Pillow | ✅ |
| [`src/publisher/cli.py`](../../src/publisher/cli.py) | підкоманда `stats-digest` | ✅ |
| `schemas/DIGEST_STATE_v1.schema.json` | схема журналу публікацій дайджестів | ✅ |
| `.github/workflows/stats-digest.yml` | ручний запуск + резервний розклад; коміт лише гілки `state` | ✅ |

Межа відповідальності: формули, обʼєднання інтервалів, унікальні будинки,
`combined`, `by_okruh`, архіви, маніфест і SHA — парсер; вибір періоду, гейт,
тексти, картинка, публікація, ідемпотентність і журнал — Publisher.

## 4. Періоди, вікна та доганяння

Усі дати й вікна — у `Europe/Kyiv`.

| Вид | Очікуваний період | Вікно автоматичного запуску | Доганяння |
|---|---|---|---|
| `weekly` | попередній завершений ISO-тиждень (`expected_weekly_period`) | Пн 08:30 — Ср 08:30 включно | до Ср 08:30 наступного тижня |
| `monthly` | попередній завершений календарний місяць (`expected_monthly_period`) | з 1-го числа 09:30 | щодня до deadline включно, поки період очікуваний |

- `--kind auto` (типово) перевіряє очікуваний тижневий період, коли зараз у
  вікні Пн 08:30 — Ср 08:30, або коли для нього вже є публікація (тоді
  перевіряються зміни джерела й доганяється відсутній канал навіть поза
  вікном). Місячний очікуваний період перевіряється з 1-го числа 09:30 і далі
  щодня: до deadline це може бути `waiting_for_complete_month`, а повний
  місяць може опублікуватися й пізніше як доганяння.
- **Bootstrap-поріг місяця:** `monthly_start_period` (типово `2026-12`, CLI
  `--monthly-start-period`) діє лише в автоматичному `auto`: очікуваний
  місяць, старіший за поріг, отримує `skipped_before_bootstrap` без fetch,
  алерту й запису стану. Це прибирає хибний overdue-алерт за перехідний
  `2026-11` до першого повного місяця. Явний `--period` або
  `--kind monthly` поріг ігнорує (його можна перевірити вручну); порожнє
  значення вимикає bootstrap-фільтр.
- `--period` — **ручний** вибір періоду. Він завжди обмежений власним вікном
  (для тижня — Пн 08:30 — Ср 08:30 після його завершення; для місяця — 1-ше
  09:30 — 3-тє 09:30 наступного місяця), якщо не задано `--force` або
  `--dry-run`. Вид періоду визначається з формату (`YYYY-WNN` / `YYYY-MM`);
  невідповідність виду або невалідний формат — `failed`, код 1.
- Поза вікном, коли публікації ще немає, елемент отримує
  `skipped_outside_window`, результат `skipped`, код 0.
- `--dry-run` і `--force` обходять **лише часове вікно**, ніколи не гейт
  якості й не журнал публікацій. `--dry-run` нічого не публікує, не пише стан і
  не надсилає алертів; він усе одно бере участь у перевірці гейту й рендері.
- Гейт завжди очікує завершений період: якщо явно вказано незавершений або
  неочікуваний період, він блокується (`expected_period` у рішенні гейту).

## 5. Гейт якості

Реалізовано в [`stats_digest.py`](../../src/publisher/stats_digest.py)
(`evaluate_quality_gate` / `validate_stats_payload`); джерело — перевірений
`stats_source` payload. Публікуємо автоматично лише якщо все істинно:

1. Запис у маніфесті є, шлях канонічний, `status == ok`, SHA-256 збігається;
   архів `stats/<kind>/<period>` має пріоритет над вітриною, а помилка
   цілісності не дає тихого fallback (`REQ-STATS-001`, `INV-STATS-001`).
2. JSON проходить відповідну схему `stats-weekly.schema.json` /
   `stats-monthly.schema.json`.
3. Період дорівнює очікуваному (попередній ISO-тиждень або попередній
   календарний місяць у `Europe/Kyiv`): `expected_period(kind, on_date)`.
   Для ручного `--period` очікуванням є сам період.
4. Повнота: `weekly.period.expected_days == covered_days == 7`; для місяця —
   `period.expected_days` = календарна кількість діб (28..31),
   `covered_days == period.expected_days`, `missing_days == []`. Для місяця
   `weeks[]` містить 4–6 суміжних фрагментів, суми `expected_days` і
   `covered_days` дорівнюють `period.expected_days` і `period.covered_days`.
   Поля `days_in_month` немає. Тиждень із 5–6 днями або місяць із пропусками
   не публікуємо.
5. `status == "ok"` і `combined.data_available == true`; частковий період зі
   `status: waiting` блокується (`INV-STATS-003`).
6. Числові інваріанти:
   - `0 <= affected_houses_week|month <= total_registry_houses` загалом і в
     кожному окрузі; суми `by_okruh[].total_houses` і
     `by_okruh[].affected_houses` дорівнюють `total_registry_houses` і
     `affected_houses_*`;
   - `avg_hours_per_affected_house` (усі секції) — у межах `0..175` для тижня
     і `0..775` для місяця; `combined.avg_daily_hours_per_affected_house` — у
     межах `0..25`; `gpv.avg_daily_outage_hours` і
     `weeks[].gpv_avg_daily_outage_hours` — `0..24`;
   - `avg_hours_per_affected_house` для `emergency`/`planned` узгоджується з
     `total_house_hours / unique_houses_*`, для `combined` і `by_okruh` — з
     годинами зіставлених будинків (допуск); `avg_daily_hours_per_affected_house`
     узгоджується з `avg_hours_per_affected_house / covered_days`;
   - `affected_addresses_pct` і `by_okruh[].affected_addresses_pct` — у
     `[0,100]` і узгоджені з лічильниками (допуск); лічильники й години
     невідʼємні;
   - жодного поля `avg_hours_per_day` і жодних меж `24/168/744` у коді немає:
     вони були б несумісні з 25-годинною добою ДСТ.
7. Період ще не опубліковано в `digest-state.json` — або це доганяння
   відсутнього каналу / виявлення зміни джерела / явний `--replace` (§6).

Якщо будь-яка умова не виконана: **нічого не публікуємо**, причина пишеться в
звіт (`gate.reasons`), надсилається один дедуплікований адмін-алерт
(`digest:gate:{kind}:{period}:{sha-or-nosha}`), результат `blocked`, код 1.
`--force` і `--dry-run` не обходять гейт.

## 6. Ідемпотентність і політика після публікації

### 6.1. `digest-state.json`

Журнал публікацій лежить на гілці `state`, схема —
`schemas/DIGEST_STATE_v1.schema.json`, поза 35-денним retention. Поля й правила —
[state §10](state.md#10-журнал-публікацій-дайджестів-digest-statejson).

- Ключ — пара `kind` + `period`; повторний запуск не створює дубль.
- Пошкоджений журнал — стоп: публікації блокуються, алерт без ключа
  дедуплікації (не можна зберегти ключ), стан не перезаписується.
- **Write-ahead intent:** `publications[].in_flight` (необовʼязкове адитивне
  поле `DIGEST_STATE_v1`: `channel`, `slot`, `started_at`, `run_id`, `revision`,
  `source_sha256`) атомарно зберігається перед кожним видимим створенням:
  Telegram `sendPhoto`/`sendMessage` (включно з `gpv_followup`) і Facebook
  `create_post` **після** завантаження неопублікованих фото. Якщо intent не
  записався, канал не викликається й елемент завершується `failed`. Після
  відповіді/помилки слот/канал оновлюється, intent очищається і все пишеться
  одним атомарним записом. Якщо запис результату не вдався після успішного
  поста, intent лишається на диску; наступний запуск не повторює створення.
  `remote_id` пишеться лише після підтвердження. `--dry-run` не пише журнал, не
  публікує й не алертить.
- **Відновлення `in_flight` на старті** (runner — до bootstrap/вікна/fetch/гейту;
  `apply_digest()` — до `same_source`/`replace`/`pending`): підтверджена ціль
  (є `remote_id` у слоті/каналі) → очистити intent, нормалізувати статуси й
  продовжити. Інакше ціль стає `unknown_outcome` (для серії — лише
  `telegram.posts[slot]`; попередні підтверджені слоти не змінюються), intent
  очищається, статуси перераховуються, `unknown_outcome`-алерт
  надсилається/дедуплікується, журнал зберігається один раз, повертається
  `unknown_outcome` без виклику каналів. `--dry-run` показує
  `unknown_outcome`/`would_send` і не змінює журнал. Старі журнали без
  `in_flight` працюють без змін.
- **Залишковий ризик GitHub Actions:** workflow комітить стан наприкінці прогону
  (`if: always()`), тому зникнення runner до commit/push втрачає intent на
  ефемерному диску. Повний zero-gap потребує per-call push у `state` або
  зовнішнього durable store; це окреме архітектурне рішення й не входить у цей
  PR. До нього at-most-once не є абсолютним.
- `last_weekly` / `last_monthly` — останній повністю підтверджений випуск;
  ніколи не рухається назад.
- **4-постова Telegram-серія (`weekly` і `monthly`, з 2026-12-25 / 2027-01-02):**
  єдине джерело істини — `telegram.posts`. На початку `apply_digest()` після
  `find_publication()` `reconcile_publication_state()` виводить із активних
  слотів `status`, `remote_id` (перший підтверджений id у канонічному порядку),
  `published_at` (з підтверджених слотів, якщо поле порожнє; для неповної серії
  — `null`) і `unknown_at`, перераховує `publications[].status` через
  `_record_status` і просуває `last_*`, коли запис став `published`. Збережені
  summary-поля лишаються в схемі для сумісності, але не впливають на рішення.
  Live-запуск зберігає виправлення один раз; `--dry-run` показує виведений стан
  у звіті, нічого не записуючи. Оператору достатньо виправити слот: внести
  `remote_id`/`published_at` або скинути слот у `null`; оновлювати
  `telegram.status`/`publications[].status` вручну не треба. Слоти з
  `unknown_outcome` автоматично не скидаються. Старі одиночні записи (`2026-W51`,
  `2026-12`) без `posts` не нормалізуються й лишаються `already_published`.

### 6.2. Повторний запуск і часткова публікація

- Успішно підтверджений канал (`remote_id`) повторно не публікується.
- **At-most-once для видимих постів:** якщо `in_flight` лишився на диску після
  збою запису результату чи падіння процесу, наступний запуск переводить ціль
  у `unknown_outcome` і не викликає `sendPhoto`/`sendMessage`/`create_post` для
  неї. Для Telegram-серії маркується лише слот із intent; попередні
  підтверджені слоти зберігаються. Ручна звірка й виправлення слота — як у
  [runbook §10](../03-operations/runbook.md#10-статистичні-дайджести).
- Для 4-постової Telegram-серії (`weekly` і `monthly`) підтверджені слоти не
  повторюються, а визначена відмова доганяється з першого непідтвердженого слота;
  `unknown_outcome` у будь-якому слоті (зокрема `gpv_followup`) блокує
  автопродовження серії до ручного розбору. Скидання оператором лише
  `posts.gpv` у `null` робить канал `partial`, і наступний запуск доганяє лише
  цей слот (і його follow-up, якщо він потрібен), не повторюючи підтверджені
  пости.
- Якщо підтверджено лише один канал, журнал зберігає його `remote_id`
  (`status: partial`); наступний запуск доганяє лише відсутній канал, для
  тієї самої ревізії.
- Невідомий результат каналу (`{"remote_id": null, "status":
  "unknown_outcome", "unknown_at": ...}`) автоматично не повторюється:
  потрібен ручний розбір, як для щоденних матеріалів. Стан запису —
  `unknown_outcome`, алерт `digest:unknown-outcome:...`.
- Канал, який ще не публікувався (або дістав визначену відмову), доганяється
  наступним запуском; якщо Facebook не був налаштований під час публікації,
  запис може бути `published` із `facebook: null`, а після ввімкнення Facebook
  відсутній канал доганяється для тієї самої ревізії.
- Визначена відмова каналу (`channel_failed`) дає алерт із ключем
  `digest:channel-failed:...` і повторну спробу каналу наступним запуском.
- **Facebook `create_post` (з 2026-12-25):** неоднозначні помилки — HTTP 5xx,
  `error.is_transient=true`, Graph code 1/2, транспортний таймаут, нечитабельна
  відповідь або відсутній `id` — дають `unknown_outcome` (`FacebookUnknownOutcome`)
  без автоповтору. Інші 4xx та явні Graph-помилки (100, 190, 200, 10, 803…)
  лишаються `failed` (`FacebookApiError`) і повторюються наступним запуском.
  Явні rate-limit коди Graph `4, 17, 32, 613` повторюються до 3 спроб; після
  вичерпання — `FacebookApiError`, не `unknown_outcome`. Будь-яка помилка
  `upload_unpublished_photo` (видимого поста ще немає) — retryable `failed`,
  навіть якщо фото лишилися сиротами. `FacebookApiError` несе `http_status` і
  `is_transient`; `_publish_to_channel()` не змінює семантику:
  `FacebookUnknownOutcome` → `unknown_outcome`, інші винятки → `failed`.
- Помилка матеріалів/рендера (`materials_error`) — блок, алерт
  `digest:materials-error:...`, нічого не публікується.

### 6.3. Зміна джерела після публікації

- Якщо `revision` **або** `source_sha256` джерела змінилися після публікації,
  Publisher **не редагує** опублікований пост. Він:
  - додає запис `post_publish_changes: {revision, source_sha256, observed_at,
    alerted}`;
  - надсилає **один** дедуплікований алерт
    `digest:post-publish-change:{kind}:{period}:r{revision}:{sha16}` (повторний
    запуск із тими самими ревізією/SHA алерт не дублює);
  - лишає пост як є; стан елемента — `post_publish_change`, результат `ok`,
    код 0.
- Якщо публікації ще не було (обидва канали `null`), свіжа ревізія просто
  приймається без алерту.
- **`--replace` — єдиний явний перепублік.** Він діє лише коли джерело
  змінилося (інша ревізія або SHA) і пост уже існує (підтверджений або
  `unknown_outcome`). Тоді створюються **нові** пости для налаштованих каналів;
  старі `remote_id` архівуються в `previous_remote_ids: [{revision, telegram,
  facebook}]`; ревізія/SHA оновлюються, `post_publish_changes` очищається,
  `first_published_at` зберігається. Старі пости не редагуються й не
  видаляються. Якщо джерело не змінилося, `--replace` — no-op
  (`already_published`).
- `--force` обходить лише часове вікно; журнал і політика після публікації
  діють завжди.

## 7. Місячний життєвий цикл у Publisher

- **Deadline:** перше число наступного місяця + `monthly_grace_days` (типово
  `7`; у CLI фіксується типовим значенням, у Python API — параметр
  `monthly_grace_days`). Для `2026-12` — `2027-01-08`.
- **До deadline**, якщо місячний архів відсутній або частковий (`status != ok`,
  `covered_days < expected_days`, непорожній `missing_days`), елемент отримує
  `waiting_for_complete_month`: **без алерту**, без запису в журнал; наступний
  щоденний запуск повторює спробу. Загальний результат —
  `waiting_for_complete_month`, код 0.
- **На/після deadline** відсутній або частковий місяць — `blocked` і один
  дедуплікований алерт `digest:monthly-overdue:{period}` (ключ у
  `alerts_sent`), код 1. Повний місяць, що проходить гейт, може опублікуватися
  й після deadline як доганяння — він не блокується.
- **Помилка цілісності/схеми/SHA/гейту** (тиждень завжди; місяць до або після
  deadline) — `blocked` і алерт `digest:gate:...` (один на
  `kind`+`period`+SHA); тижневий частковий період теж блокується, а не чекає.
- **Часткові дані ніколи не публікуються**: гейт не обходиться ні `--force`, ні
  `--dry-run`, ні ручним `--period`.
- Парсерна сторона (draft, showcase лише повний заморожений місяць,
  bootstrap-tail guard, захист сирих даних, `--month`) — §2.3 і
  [parser-stats-changes](parser-stats-changes.md).

## 8. Тексти й картки

- **Тексти** живуть у `messages/uk.yml` (простір `stats_digest.*`), а не в коді;
  числа форматуються українською (пробіл як роздільник тисяч, кома в десяткових,
  правильні відмінки). `summary_text` парсера не використовується.
- **Telegram (`weekly` і `monthly`):** 4 окремі фото-пости у порядку
  `summary → gpv → outages → okrugs` (пости 2–4 тихі, `disable_notification=true`),
  підпис кожного фото ≤ **1024 видимих символів**; якщо деталізація картки 2
  (`gpv`) не вміщується, вона йде окремим тихим текстовим постом-продовженням
  (`gpv_followup`, ліміт `4096`). У нових текстах серії не використовується гола
  абревіатура «ГПВ» — повна форма «графік погодинних відключень».
- **Facebook (`weekly` і `monthly`):** 4 квадратні картки **1440×1440**
  (`THEME_LIGHT_FB`) в одній каруселі + єдиний plain-text пост (без HTML, без
  голої абревіатури «ГПВ») із підсумками всіх слайдів, методикою й посиланням
  на застосунок.
- **Надійність створення у Facebook (з 2026-12-25):** та сама класифікація
  помилок діє для одиночного поста й 4-карткової каруселі: неоднозначний
  `create_post` → `unknown_outcome` (алерт `unknown_outcome`, без автоповтору);
  визначена відмова → `failed`; помилка `upload_unpublished_photo` завжди
  retryable `failed`. У звіті `alerts[].category` для неоднозначного створення —
  `unknown_outcome`, а не `channel_failed`.
- **Картки (Pillow, детерміновані RGB PNG; палітра, шрифти й QR — із `design/design.json`):**
  - Тижневий (`weekly`): картка 2 (`gpv`) — теплова карта **12 підчерг × 7 днів**
    + колонка «Тиждень» (шкала `168 год`).
  - Місячний (`monthly`, з 2027-01-02): картка 2 (`gpv`) — теплова карта
    **12 підчерг × 4–6 тижневих фрагментів** (середньодобові `год/добу`) +
    колонка «Місяць» (шкала `expected_days × 24 год`, напр. `744 год` для грудня).
  - Картки 1 (`summary`), 3 (`outages`) і 4 (`okrugs`) мають спільний layout для
    тижня й місяця з відповідними підписами періоду й масштабом годин.
  - Стара спільна картка `1080×1350` (`render_stats_digest*`) збережена в коді
    для зворотної сумісності.
  - Той самий вхід дає ті самі байти PNG.
- **Частковий або невалідний payload** (`status != ok`, неповне покриття,
  пошкоджена структура) не рендериться: `build_digest_texts`,
  `build_{weekly,monthly}_telegram_posts`, `build_facebook_{weekly,monthly}_text`
  і `render_*` кидають `ValueError` (`INV-STATS-003`).

## 9. CLI, звіт і коди виходу

Синтаксис і приклади — [cli](../04-reference/cli.md); семантика прапорців —
[modes-and-flags](../03-operations/modes-and-flags.md#6-режим-stats-digest).

```bash
uv run python -m publisher.cli stats-digest --kind auto --dry-run \
  --state-dir ../state_branch --report-out ../stats-digest-report.json \
  --image-out ../digest-preview.png
```

| Прапорець | Типове | Призначення |
|---|---|---|
| `--kind` | `auto` | `auto` \| `weekly` \| `monthly` |
| `--period` | — | ручний період `YYYY-WNN` / `YYYY-MM`; вид визначається з формату |
| `--dry-run` | вимк. | перевірити, відрендерити, нічого не публікувати/писати/алертити; обходить вікно, не гейт |
| `--force` | вимк. | обійти часове вікно (не гейт і не журнал) |
| `--replace` | вимк. | явно перепублікувати змінене джерело новим постом (старі id зберігаються) |
| `--state-dir` | `state-data` | каталог зі `digest-state.json` (робоча копія гілки `state`) |
| `--fixtures` | — | каталог фікстур (`manifest.json` + `archive-stats-<kind>-<period>.json`) замість мережі |
| `--report-out` | — | шлях звіту; у живому запуску типово `<state-dir>/stats-digest-report.json`, у `dry-run` — лише якщо задано |
| `--image-out` | — | `.png` — базове імʼя (для 4-карткових серій `weekly` і `monthly` записує 4 файли `*-1-summary.png`…`*-4-okrugs.png` у `image_outs`); інше — каталог із `<kind>-<period>-<index>-<slot>.png`; працює і в `dry-run` |
| `--monthly-start-period` | `2026-12` | bootstrap-поріг для `auto`: очікувані місяці до нього пропускаються як `skipped_before_bootstrap`; порожнє значення вимикає фільтр | явний `--period`/`--kind monthly` не фільтрується; поріг не впливає на weekly |

Звіт (`stats-digest-report.json`) містить `schema_version`, `command`
(`stats-digest`), `run_id`, `started_at`, `finished_at`, `duration_ms`, `mode`
(запитаний `--kind`), `requested_period`, `dry_run`, `force`, `replace`,
`monthly_grace_days`, `result`, `exit_code`, `last_weekly`, `last_monthly`,
`alerts`, `items[]`. Елемент `items[]`: `kind` (фактичний `weekly`/`monthly`),
`period`, `state`, `reason`, `gate` (`GateDecision.as_dict()` або `null`),
`source_sha256`, `revision`, `channels` (`telegram`/`facebook`: `state`,
`remote_id`, `published_at`/`unknown_at`, `error`), `alerts[]` (`key`,
`category`, `status`, `text`, `error`), `would_publish`, `post_publish_change`,
`window` (`start`, `end`, `open`, `deadline`), `state_changed`, `image_out`,
`error`.

**Коди виходу:** `0` — `ok`, `waiting_for_complete_month`, `skipped`,
`dry_run`; `1` — `blocked`, `failed` (зокрема пошкоджений журнал, часткова
публікація/`unknown_outcome`, невалідні аргументи періоду); `2` — помилка
розбору аргументів argparse.

**Стан елемента (`items[].state`):** `published`, `replaced`,
`already_published`, `post_publish_change`, `partial`, `unknown_outcome`,
`waiting_for_complete_month`, `blocked`, `failed`, `skipped_outside_window`,
`dry_run`. **Стан каналу (`channels.*.state`):** `published`,
`already_published`, `unknown_outcome`, `failed`, `pending`, `dry_run`,
`not_configured`. **Статус алерту (`alerts[].status`):** `sent`, `deduped`,
`would_send`, `not_configured`, `failed`. Загальний `result`: будь-який
`failed`/`partial`/`unknown_outcome` → `failed`; інакше будь-який `blocked` →
`blocked`; інакше `dry_run` → `dry_run`; інакше будь-який `published`/`replaced`
→ `ok`; інакше очікування → `waiting_for_complete_month`; інакше
`already_published`/`post_publish_change` → `ok`; інакше `skipped`.

**Живий запуск без жодного налаштованого каналу** (немає Telegram- чи
Facebook-клієнта) дає елемент `failed` з `error: "no_channels"` і код 1 — на
відміну від щоденних режимів, де не налаштований канал тихо пропускається.
Помилка запису звіту додає `report_error` і примушує `failed`/1.

## 10. Workflow `stats-digest.yml`

- **Тригери:** `workflow_dispatch` із входами `kind` (`auto`/`weekly`/`monthly`,
  типово `auto`), `period`, `dry_run`, `force`, `replace`; резервний
  `schedule` — `30 5 * * *`, `30 6 * * *`, `30 7 * * *` UTC (пари для зимового
  й літнього часу; зайво ранній запуск — безпечний no-op, бо вікно перевіряє
  код).
- **Серіалізація:** спільна з щоденним паблішером група
  `concurrency: {group: publisher-main, cancel-in-progress: false}` — щоденний
  і тижневий/місячний запуски виконуються строго по черзі, що унеможливлює
  вклинювання щоденних постів посеред 4-постової серії Telegram та гонки запису
  в гілку `state`. **Права:** `contents: write` (на рівні workflow).
- **Кроки:** checkout `main` (код), checkout гілки `state` у `state_branch`;
  `uv sync --frozen`; `uv run python -m publisher.cli stats-digest` із
  `--state-dir ../state_branch`; коміт гілки `state`.
- **Коміт лише гілки `state`:** `git add digest-state.json
  stats-digest-report.json`; коміт `state: stats digest <дата>` і push в
  `origin state` (до 3 спроб із `pull --rebase`). Гілка `feed` не
  checkout-иться й не комітиться; артефакти Actions не використовуються.
- **`dry-run`:** передає `--dry-run` і `--report-out
  ../stats-digest-report.json` (поза робочою копією гілки `state`); крок коміту
  не виконується.
- **Живий запуск:** `--report-out` не передається — звіт пишеться типово в
  `state_branch/stats-digest-report.json` і комітиться разом із журналом.
- **Секрети/змінні:** ті самі `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`,
  `TELEGRAM_ADMIN_CHAT_ID`, `FACEBOOK_ENABLED`, `FACEBOOK_PAGE_ID`,
  `FACEBOOK_PAGE_ACCESS_TOKEN`, `FACEBOOK_GRAPH_API_VERSION`, що й у щоденного
  паблішера; входи `workflow_dispatch` передаються як `DIGEST_*`.
- **Зовнішній розклад:** основні щоденні виклики (08:30 і 09:30 Europe/Kyiv)
  виконуються тими самими задачами cron-job.org, що й щоденний паблішер, із
  `kind=auto`; GitHub-розклад — резерв. Перший живий запуск workflow ще не
  виконувався.

## 11. Алерти й моніторинг

Алерти йдуть наявним адмін-клієнтом Telegram (`TELEGRAM_BOT_TOKEN` +
`TELEGRAM_ADMIN_CHAT_ID`, `send_message`), без нового каналу. У `dry-run`
алерти не надсилаються; у звіті статус `would_send` / `deduped` /
`not_configured`. Невдала відправка не додається в `alerts_sent` і
повторюється наступним запуском. Ключі дедуплікації зберігаються в
`digest-state.json.alerts_sent`:

| Коли | Ключ | Поведінка |
|---|---|---|
| Помилка цілісності/схеми/SHA/гейту (тиждень або місяць) | `digest:gate:{kind}:{period}:{sha-or-nosha}` | один алерт на період+SHA; `blocked`, код 1 |
| Місяць відсутній/частковий на/після deadline | `digest:monthly-overdue:{period}` | один алерт; `blocked`, код 1 |
| Зміна джерела після публікації | `digest:post-publish-change:{kind}:{period}:r{revision}:{sha16}` | один алерт на нову ревізію/SHA; пост не редагується |
| Невідомий результат каналу | `digest:unknown-outcome:{kind}:{period}:{channel}:r{revision}:{sha16}` | без автоповтору; ручний розбір |
| Визначена відмова каналу | `digest:channel-failed:{kind}:{period}:{channel}:r{revision}:{sha16}:{err8}` | алерт; повтор каналу наступним запуском |
| Помилка матеріалів/рендера | `digest:materials-error:{kind}:{period}:r{revision}:{sha16}` | `blocked`; нічого не публікується |
| Пошкоджений журнал / помилка запису | без ключа (нема куди зберегти) | алерт щораза; стан не перезаписується |

- До monthly deadline відсутній/частковий місяць **не** алертить
  (`waiting_for_complete_month`).
- Категорії в звіті: `gate`, `monthly_overdue`, `post_publish_change`,
  `unknown_outcome`, `channel_failed`, `materials_error`, `state_corrupt`,
  `state_write_error`.
- Щоденні перевірки оператора й дії за алертами — [monitoring](../03-operations/monitoring.md)
  і [runbook](../03-operations/runbook.md).
- Тексти алертів живуть у `messages/uk.yml` (`stats_digest.alerts.*`), як і
  тексти постів; динамічні значення екрануються кодом.

## 12. Вимоги, інваріанти й перевірки

| ID | Що забезпечує | Тести |
|---|---|---|
| `REQ-STATS-001` | `stats_source`: маніфест, шлях, схема, період, статус, SHA; архів > вітрина; без fallback | `tests/test_stats_source.py` |
| `REQ-STATS-002` | гейт якості: повний період, `status ok`, `data_available`, `by_okruh`, межі 25/175/775 | `tests/test_stats_digest.py` |
| `REQ-STATS-003` | один pipeline/CLI: вікна, доганяння, прапорці, звіт, коди виходу, workflow | `tests/test_stats_digest_runner.py`, `tests/test_stats_digest_cli.py`, `tests/test_stats_digest_apply.py`, `tests/test_workflows.py` |
| `REQ-STATS-004` | `digest-state.json`, ідемпотентність, часткова публікація, `post_publish_changes`, `--replace` | `tests/test_digest_state.py`, `tests/test_stats_digest_apply.py`, `tests/test_stats_digest_runner.py`, `tests/test_workflows.py` |
| `REQ-STATS-005` | місячний lifecycle: `waiting_for_complete_month`, deadline-алерт, showcase лише повний | `tests/test_stats_digest_runner.py`, `tests/test_stats_digest_apply.py`, `tests/test_stats_digest_cli.py` |
| `REQ-STATS-006` | тексти з `messages/uk.yml`, 4-карткові серії Telegram (`THEME_DARK_TG`) і каруселі Facebook 1440×1440 (`THEME_LIGHT_FB`) для тижня й місяця (стара картка 1080×1350 збережена для сумісності), підпис ≤ 1024 (+ `gpv_followup`), частковий не рендериться | `tests/test_stats_digest_materials.py`, `tests/test_stats_digest_graphics.py` |
| `INV-STATS-001` | невалідний/частковий stats не проходить гейт | `tests/test_stats_source.py`, `tests/test_stats_digest.py` |
| `INV-STATS-002` | опублікований дайджест не редагується; повтор без дубля; `--replace` зберігає старі id | `tests/test_digest_state.py`, `tests/test_stats_digest_apply.py`, `tests/test_stats_digest_runner.py` |
| `INV-STATS-003` | неповний період не публікується/не рендериться; `--force`/`--dry-run` не обходять гейт; deadline-алерти | `tests/test_stats_digest.py`, `tests/test_stats_digest_runner.py`, `tests/test_stats_digest_apply.py`, `tests/test_stats_digest_graphics.py` |

Повні переліки — [матриця вимог](../04-reference/generated/requirements-matrix.md)
і [інваріанти](../04-reference/generated/invariants.md). Парсерні тести
(готовність, ревізії, monthly lifecycle) живуть у `Parser-SvitloSk-2` і
перелічені в [parser-stats-changes](parser-stats-changes.md).

## 13. Стан реалізації й що лишається

**Реалізовано (2026-12-22/23):**

- парсер: `stats_readiness`, повнота як єдиний критерій `status: ok`,
  стабільні ревізії weekly/monthly, місячний draft/showcase/grace/bootstrap-tail,
  захист сирих даних до deadline, `--month` backfill, `status/stats.json`
  `weekly_digest`/`monthly_digest`, тести й документація парсера;
- Publisher: `stats_source`, гейт якості з паритетом перевірок, `digest_state`,
  `stats_digest_runner`/`apply`, тексти `messages/uk.yml`, картка 1080×1350,
  підкоманда `stats-digest`, `digest-state.json` + `stats-digest-report.json` на
  гілці `state`, workflow `stats-digest.yml`, алерти з дедуплікацією;
- bootstrap-поріг `auto` (`--monthly-start-period`, типово `2026-12`): перехідний
  `2026-11` пропускається як `skipped_before_bootstrap` без fetch/алерту/запису;
  явний `--period`/`--kind monthly` не фільтрується;
- реєстри: `REQ-STATS-003`…`006`, `INV-STATS-002`/`003`, тести й документація.
- живий `dry-run` на даних парсера 2026-12-23 10:05 Kyiv: W51 (SHA
  `2bbbfc144f13…`, rev 1) пройшов гейт, exit 0, PNG і звіт записано лише в
  явно задані шляхи, `digest-state.json` не створено.
- **Тестовий випуск W51 (23.12):** `stats-digest.yml` → `workflow_dispatch`
  (`kind=weekly`, `period=2026-W51`, `force=true`). Facebook опубліковано
  (`remote_id 1358327224024741_122135737851479201`), Telegram дав
  `unknown_outcome`; публічний `@SvitloSkJournal` перевірено — поста не було,
  тому `digest-state.json` вручну скинуто на `telegram: null` (Facebook id
  збережено), повторний запуск опублікував лише Telegram (`message_id 2086`);
  третій запуск — `already_published` без дублів. Стан: `last_weekly=2026-W51`,
  `status=published`.
- **Workflow перевірено після fix `3f5295f`:** auto `dry-run` (run
  `51319966732`) — success, weekly `dry_run`, monthly `2026-11`
  `skipped_before_bootstrap`, exit 0; живий W51 — runs `51320289780` (partial
  Telegram), `51321198726` (catch-up success), `51321854880` (`already_published`).

- **Тижнева серія Telegram і карусель Facebook (2026-12-24/25):**
  - Telegram (`kind="weekly"`): 4 окремі безрамкові картки `THEME_DARK_TG`
    (`#1E293B`, чистий силует лампочки з `design/assets/etalon-bulb-path.svg`
    без фону, футер `Джерело: аналітика SvitloSk` + `1 / 4`…`4 / 4`) у суворому
    порядку `summary → gpv → outages → okrugs` (`disable_notification=true` для
    постів 2–4, без `reply_to_message_id`, зупинка при `failed`/`unknown_outcome`
    на будь-якому слоті). Журнал `DIGEST_STATE_v1` розширено зворотно-сумісним
    `telegramSeriesResult` (`posts: {summary, gpv, outages, okrugs}`).
  - Facebook (`kind="weekly"`): окремий pure-Pillow рендерер
    [`src/publisher/graphics/stats_digest_facebook.py`](../../src/publisher/graphics/stats_digest_facebook.py)
    на 4 квадратні картки `1440×1440` (`THEME_LIGHT_FB`, `#F6F2EA`, «Швейцарська
    типографіка»): слайд 1 із 3 компактними тизерами (`02 · ГРАФІК`, `03 · ПОДІЇ`,
    `04 · ОКРУГИ`), слайд 2 зі світлою тепловою матрицею 12×7, слайд 3 із
    горизонтальними смугами та підсіткою топ-4 н.п. 2×2, слайд 4 «місто першим →
    старостинські округи → помаранчевий розділювач `найменше без світла`». Усі 4
    фото завантажуються через `upload_unpublished_photo` і публікуються одним
    `create_post(message, [id1..id4])` без змін схеми `DIGEST_STATE_v1`.
  - Крос-канальні правила тижневих текстів (`messages/uk.yml`, без HTML у
    Facebook, без абревіатури «ГПВ» — повна форма «графік погодинних
    відключень», без слова «фактичні» щодо графіків обленерго): формулювання
    перетину Варіант А («якщо різні відключення збігалися в часі, ці години
    враховано один раз»), умовна примітка Варіант М1 із точною сумою адрес по 12
    підчергах, помаранчевий підпис `найменше без світла` на обох каналах
    (`#FF8A3D` у Telegram, `#C24D0D` у Facebook). Посилання на застосунок
    залишено у Facebook і прибрано в Telegram Пості 4. Місячний дайджест не
    змінювався.
  - **Надійність публікації (2026-12-25):**
    - `stats-digest.yml` використовує спільну чергу `concurrency.group:
      publisher-main` із `publisher.yml`;
    - Telegram Пост 2 (`gpv`) без стиснення: коли повний підпис перевищує
      `1024` видимі символи, під фото лишається заголовок і лід, а повна
      деталізація публікується тихим текстовим постом-продовженням
      (`sendMessage`, `disable_notification=true`, ліміт `4096`), що
      ідемпотентно фіксується в необовʼязковому слоті `gpv_followup` схеми
      `DIGEST_STATE_v1`;
    - `RealFacebookClient.upload_unpublished_photo` / `create_post` повторюють
      виключно визначені rate-limit помилки Graph (`4, 17, 32, 613`); помилка
      або таймаут на етапі `upload_unpublished_photo` тепер трактується як
      retryable `failed` (не `unknown_outcome`), бо пост на `/feed` ще не
      створювався;
    - для `kind="weekly"` прибрано зайвий рендер старої `1080×1350` картки;
      `_run_stats_digest` у CLI тепер враховує `PUBLISHER_SOURCE_DATA_URL`.
  - **Write-ahead intent і нормалізація (2026-12-26):** `publications[].in_flight`
    (адитивне необовʼязкове поле `DIGEST_STATE_v1`) пишеться перед кожним
    видимим Telegram/Facebook створенням; `recover_in_flight_intent()` на старті
    очищає підтверджену ціль або переводить неї у `unknown_outcome` без
    автоповтору (runner робить це до bootstrap/вікна/fetch/гейту,
    `apply_digest()` — до `same_source`/`replace`/`pending`). Для тижневої
    Telegram-серії статус/`remote_id`/`published_at`/`unknown_at` виводяться зі
    слотів (`reconcile_publication_state()`); виправлення оператором лише слота
    автоматично нормалізує журнал. Деталі й тести — у [state §10](state.md),
    [runbook §10](../03-operations/runbook.md#10-статистичні-дайджести),
    [recovery §7](../03-operations/recovery.md#7-дайджести) і
    [monitoring §10](../03-operations/monitoring.md#10-алерти-статистичних-дайджестів).

  - **Живі офіційні випуски й місячна карусель (2026-12-28 – 2027-01-02):**
    - `2026-W52` (офіційний тижневий) опубліковано `2026-12-28 08:31`: Telegram —
      4-постова серія (`2280–2283`), Facebook — 4-карткова карусель
      (`1358327224024741_122136878799479201`).
    - `2026-12` (перший місячний) після вирівнювання гейту й `weeks[].coverage`
      (`3fa5153`) опубліковано `2027-01-01 15:52`: Telegram — одиночний пост
      (`2478`), Facebook — одиночний пост (`1358327224024741_122137898229479201`).
      Подальші запуски бачать обидва випуски як `already_published`.
    - **2027-01-02 — місячний дайджест у форматі 4-карткової серії/каруселі:**
      додано `monthly_series` / `facebook_monthly` у `messages/uk.yml`,
      `monthly_gpv_week_matrix()` і узагальнені білдери в
      `stats_digest_materials.py`, узагальнені рендерери `render_monthly_*` та
      `render_facebook_monthly_*` (картка 2 — `12 підчерг × 4–6 тижневих
      фрагментів` у `год/добу` + колонка «Місяць» зі шкалою `expected_days × 24`),
      підключено в `stats_digest_runner.py`. Усі 8 карток візуально перевірено
      на реальному `2026-12.json` (**0 накладань тексту**); вже опублікований
      `2026-12` у каналах не змінюється — новий формат увімкнеться з **`2027-01`**
      (`2027-02-01 09:30`).

**Що ще не зроблено (не вважати виконаним):**

**Повний zero-gap write-ahead не закритий:** `stats-digest.yml` комітить стан
наприкінці прогону (`if: always()`), тому зникнення runner до commit/push
втрачає `in_flight` на ефемерному диску. Потрібен per-call push у `state` або
зовнішній durable store — окреме архітектурне рішення, не змішувати з цим PR.
До нього at-most-once не є абсолютним; це свідомий залишковий ризик.

1. **Наступний живий місячний випуск у новому форматі:** `2026-W52` (`28.12`) і
   `2026-12` (`01.01`, старий однопостовий формат) уже опубліковані наживо;
   перший місячний випуск у форматі 4-карткової серії Telegram + каруселі
   Facebook — **`2027-01`** (`2027-02-01 09:30`). Перед ним варто виконати
   ручний `workflow_dispatch` (`dry_run: true`, `kind: monthly`,
   `period: 2026-12`).
2. **Зовнішній cron-job.org:** планове спрацювання підтверджене живими
   публікаціями `2026-W52` (28.12 о 08:31) і щоденними перевірками. GitHub
   `schedule` лишається резервом.
3. **Golden-еталони карток:** рендер тижневої й місячної серій детермінований
   і покритий overlap-тестами; окремих golden-еталонів у `design/golden/` і
   блоку в `design.json` для `stats_digest` ще немає.
4. **Push і CI:** попередні зміни опубліковано в GitHub; після перевірки прев'ю
   місячної каруселі (`2027-01-02`) — коміт і push `main`.

Історія: рішення власника 2026-12-21 → [план 0–6]; парсер `4c84f41`/`6d59bbe`
(місячна аналітика, архіви, SHA) → Publisher `stats_source`/гейт; аудит 22–23.12
(готовність періоду, ревізії, draft/grace) → парсерний коміт `cdf6ce9`, повний
pipeline, CLI, workflow і документація; `CONTRACT.lock.yml` і знімок схем
оновлено на `cdf6ce9`. Записи — [changelog](../07-history/changelog.md) і
[worklog](../07-history/worklog.md).
