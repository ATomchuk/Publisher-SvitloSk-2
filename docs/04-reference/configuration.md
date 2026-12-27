# Довідник конфігурації

> **Статус:** `implemented` · **Реалізовано:** змінні середовища, гілки й прапорець Facebook — так; журнал `digest-state.json` і `stats-digest-report.json` на гілці `state` — 2026-12-22; числові параметри у звіті — ні (див. §7) · **ADR:** ADR-0005, ADR-0006 · **Оновлено:** 2026-12-22

Що задається ззовні: змінні середовища, секрети, гілки репозиторію й числові
параметри. Значення належать захищеним налаштуванням середовища, а не
документації; тут — назви, призначення й правила поводження з ними.

## 1. Змінні середовища

| Змінна | Призначення | Обовʼязковість | Хто читає | Секрет |
|---|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | бот для публікацій і алертів | для Telegram і для алертів | код публікації, сторож | **так** |
| `TELEGRAM_CHAT_ID` | канал, куди публікуються матеріали | для Telegram | код публікації | **так** |
| `TELEGRAM_ADMIN_CHAT_ID` | чат адміністратора для алертів | для алертів | код публікації, сторож | **так** |
| `FACEBOOK_ENABLED` | прапорець публікації у Facebook | для Facebook | код публікації (значення береться зі змінної воркфлоу) | ні |
| `FACEBOOK_PAGE_ID` | сторінка, куди публікується | для Facebook | код публікації, тест доступу | так у Secrets: не таємниця, але тримається разом із токеном |
| `FACEBOOK_PAGE_ACCESS_TOKEN` | токен сторінки | для Facebook | код публікації, тест доступу | **так** |
| `FACEBOOK_GRAPH_API_VERSION` | версія Graph API | ні — є типова | код публікації, тест доступу | ні |
| `PUBLISHER_SOURCE_DATA_URL` | база Raw для наборів даних парсера | ні — є типова | код джерела | ні |
| `PUBLISHER_SOURCE_MAIN_URL` | база Raw для профілю громади | ні — є типова | код джерела | ні |
| `PUBLISHER_FORCE` | `true` — пропустити гейт контрольних сум | ні | гейт воркфлоу (виставляє сам воркфлоу) | ні |
| `PUBLISHER_LANG` | мова текстів продукту: каталог `messages/<lang>.yml` (типово `uk`) | ні | рендер текстів, алерти | ні |
| `GITHUB_REPOSITORY` | репозиторій, з якого сторож будує Raw-адресу `meta.json` | у GitHub Actions | сторож (видає Actions) | ні, службовий |
| `GITHUB_TOKEN` | службовий токен воркфлоу для читання попереднього прогону `watchdog.yml` (дедуплікація повторів) | ні (fail-open) | сторож (видає Actions) | **так**, службовий |
| `GITHUB_RUN_ID` | ID поточного прогону, щоб не порівнювати сторожа із самим собою | ні | сторож (видає Actions) | ні, службовий |
| `MODE_INPUT` | обраний режим із ручного запуску | ні | оболонка воркфлоу, не код | ні |
| `DIGEST_KIND`, `DIGEST_PERIOD`, `DIGEST_DRY_RUN`, `DIGEST_FORCE`, `DIGEST_REPLACE` | входи `workflow_dispatch` для `stats-digest.yml` | ні (типово `auto`, порожній період, `false`) | оболонка воркфлоу `stats-digest.yml`, не код | ні |

Локально ті самі змінні задаються у `.env` поза репозиторієм. Файл `.env` у
репозиторій не потрапляє ніколи.

Порога-змінної у сторожа свіжості немає: він бере
`freshness.stale_after_minutes` з `meta.json` гілки `feed` (типово 90 хв), а
ручний запуск може перекрити його прапорцем `--threshold-minutes`. Вік даних
парсера (`publisher.data_age_seconds`) перевіряється проти типового порогу
360 хв (`--max-data-age-minutes`, `0` вимикає). Для читання публічного
`meta.json` через Raw токен не потрібен; `GITHUB_TOKEN` з правом
`actions: read` використовується лише для дедуплікації повторних алертів
(`--dedup-workflow watchdog.yml`).

## 2. Секрети проти змінних

| Сховище GitHub | Що там лежить |
|---|---|
| **Secrets** | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ADMIN_CHAT_ID`, `FACEBOOK_PAGE_ID`, `FACEBOOK_PAGE_ACCESS_TOKEN` |
| **Variables** | `FACEBOOK_ENABLED`, `FACEBOOK_GRAPH_API_VERSION` |

Правило: **секрети ніколи не потрапляють у репозиторій, звіт запуску, памʼять
станів або логи.** Ні код, ні приклади, ні повідомлення про помилки не містять
токенів, `chat_id`, `page_id` чи URL із секретами. Звіт перевіряється тестом на
відсутність цих полів; алерт несе лише категорію причини, ключі матеріалів і
номер запуску. Секрети не дублюються у змінних і навпаки: прапорець і версія API
секретами не є, а токен у змінній — помилка.

## 3. Гілки репозиторію

| Гілка | Що в ній лежить | Хто пише |
|---|---|---|
| `main` | код, схеми, дизайн-пакет, документація | люди й агенти |
| `state` | `state.json`, `run-report.json`, `feed-report.json`, `digest-state.json`, `stats-digest-report.json`; за ADR-0006 — ще `journal/<дата>.json`, `reports/<дата>.jsonl` | воркфлоу паблішера та `stats-digest.yml` службовим токеном; людина — лише відновлення |
| `feed` | `data/daily.json`, `data/meta.json`; обслуговує GitHub Pages | воркфлоу паблішера службовим токеном |

Окремого секрета для запису гілок `state` і `feed` немає: використовується
службовий токен воркфлоу з правом `contents: write`. Памʼять у `main` не
комітиться. Деталі життєвого циклу — [state](../02-spec/state.md) і
[channels](../01-product/channels.md).

## 4. Числові параметри

Значення задаються кодом і середовищем; фактичні параметри конкретного запуску
мусять бути в звіті (цільова вимога §6.5 ТЗ). Орієнтири:

| Параметр | Значення в коді | Де визначено |
|---|---|---|
| Зʼєднання з джерелом / відповідь | 10 с / 30 с | `src/publisher/source.py` |
| Повтори завантаження Raw GitHub | до 4 повторів (5 спроб), backoff 2/4/8/16 с ±20%; 429/5xx/транспорт/невалідний JSON; інші 4xx — без повтору | `src/publisher/source.py` |
| Спільний бюджет завантаження джерела | 120 с на весь `SourceClient.collect()`; після вичерпання retry або дедлайну решта fetch пропускається без нових спроб | `src/publisher/source.py`: `FetchBudget`, `DEFAULT_FETCH_BUDGET_SECONDS` |
| Повтори `fetch_meta` сторожа | до 3 (4 спроби), backoff 2/4/8 с ±20%; 429/5xx/мережа; 404 та невалідний JSON — без повтору | `tools/feed_watchdog.py` |
| Таймаути job-ів Actions | Publisher 15 хв, Stats digest 10 хв, Publisher watchdog 5 хв | `.github/workflows/{publisher,stats-digest,watchdog}.yml` |
| Таймаут запиту до Telegram | 30 с | `src/publisher/telegram_client.py` |
| Таймаут запиту до Facebook | 30 с | `src/publisher/facebook_client.py` |
| Пауза між викликами Telegram | не менше 1 с | `src/publisher/telegram_client.py` |
| Повтори ідемпотентних операцій | до 3 із наростанням затримки | клієнти обох каналів |
| Повтори створень | 0 для неоднозначних; для Facebook — до 3 лише для явних rate-limit Graph `4, 17, 32, 613` | `src/publisher/facebook_client.py`; після вичерпання — `failed`, не `unknown_outcome` |
| Ключів у тексті алерту | до 5 | `src/publisher/alerts.py` |
| Поріг сторожа свіжості | 90 хв (`freshness.stale_after_minutes` у `meta.json`) | `tools/feed_watchdog.py`; ручний запуск — прапорець `--threshold-minutes` |
| Поріг віку даних парсера у сторожа | 360 хв (`publisher.data_age_seconds` у `meta.json`) | `tools/feed_watchdog.py`; прапорець `--max-data-age-minutes` (`0` вимикає) |
| Блокування запуску (TTL) | 30 хв, файл `run.lock.json` у каталозі стану | `src/publisher/lock.py`; прапорець `--lock-ttl-minutes`; серіалізацію додатково дає `concurrency` Actions |

**Facebook: неоднозначність і повтори (з 2026-12-25).** `FacebookApiError`
містить `http_status` і `is_transient`; для `create_post` HTTP 5xx,
`error.is_transient=true`, Graph code 1/2, таймаут/транспорт, нечитабельна
відповідь або відсутній `id` дають `FacebookUnknownOutcome` → `unknown_outcome`
без автоповтору. Інші 4xx та явні Graph-помилки (100, 190, 200, 10, 803…)
лишаються `FacebookApiError` → `failed` і повторюються наступним запуском.
`upload_unpublished_photo` завжди retryable `failed`: видимого поста ще немає.

## 5. Прапорець `FACEBOOK_ENABLED`

Порядок безпечного ввімкнення:

1. переконатися, що задані `FACEBOOK_PAGE_ID`, `FACEBOOK_PAGE_ACCESS_TOKEN` і
   `FACEBOOK_GRAPH_API_VERSION`, і виставити `FACEBOOK_ENABLED` у
   `true`/`1`/`yes` — без прапорця `facebook-only` не створить клієнт і нічого
   не перевірить;
2. прогнати `facebook-only` — перевірка лише на сторінці, журнал доби Telegram
   не чіпається;
3. зробити один `full` і перевірити сторінку вручну.

Вимкнення — прибрати або знецінити прапорець; доступ і токен при цьому не
змінюються. Перевірка доступу без правок живої стрічки — окремий ручний воркфлоу
`Facebook live test`. Процедура — [runbook](../03-operations/runbook.md).

## 6. Ротація токенів

Коротко: створити новий токен → оновити секрет → `dry-run` → один `full` →
переконатися, що публікація й алерти працюють → відкликати старий. Той самий
порядок для токена сторінки Facebook. Повна процедура — [runbook](../03-operations/runbook.md).

## 7. Розбіжність із поточною реалізацією

Норма вимагає, щоб фактичні числові параметри запуску були у звіті. Зараз блок
`config` містить лише позначки «configured / not-configured», тому таблиця §4 —
орієнтири з коду, а не запис конкретного запуску. Внутрішній файл-лок із TTL
є (`run.lock.json`, 30 хв, `--lock-ttl-minutes`, код виходу 3); додатково
серіалізацію дає `concurrency` GitHub Actions.

Див. також [режими й прапорці](../03-operations/modes-and-flags.md) і
[звіт запуску](../02-spec/state.md).
