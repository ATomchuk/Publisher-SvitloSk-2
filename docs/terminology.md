# Термінологія Publisher-SvitloSk

> Актуально · Оновлено: 2026-12-23 · Джерело істини: `terminology/terms.yaml`

Цей довідник **сформований** з машинного реєстру `terminology/terms.yaml`.
Його генерує `tools/term_render.py`; вручну не редагується.
Він фіксує канонічні українські та англійські назви, визначення й аліаси.
Правила найменування — у [`terminology/naming-rules.md`](../terminology/naming-rules.md).

**Ключове правило:** `id` — незмінний ASCII-ключ. Перекладається лише `uk`/`en`, ніколи `id`.

Терміни зі статусом `proposed` — **заплановані**; вони не діють до створення відповідних схем і коду.
Позначка *(shared:parser)* — термін, спільний із Parser-SvitloSk-2 з тими самими uk/en лейблами.

---

## 1. Навіщо це потрібно

- Запобігає дрейфу назв між документацією, кодом, схемами та шляхами даних.
- Дає стабільні ключі для майбутньої двомовної специфікації (uk/en).
- Дозволяє автоматично перевіряти вживання термінів (`tools/term_lint.py`).

Поточні зафіксовані рішення:

- `event_uid` — незмінний первинний ID події; у каналі даних паблішера `id` події дорівнює `event_uid` без змін;
- `post_id` — саме ідентифікатор поста Facebook, не id об'єкта фото;
- режим запуску `rollover` (`enum.run.mode`) і процес `process.rollover` (естафета доби) — різні концепти з однаковим рядком;
- `schema_version` парсера — рядок `"1.0"`, каналу даних паблішера — ціле число `1`; типи свідомо різні.

---

## 2. Доменні терміни

| ID | Українською | English | Визначення | Аліаси |
|---|---|---|---|---|
| `term.gpv` *(shared:parser)* | ГПВ | hourly outage schedule | Графік погодинних відключень для 12 підчерг; не містить адрес. | *графік погодинних відключень*, *погодинні відключення* |
| `term.subqueue` *(shared:parser)* | підчерга | subqueue | Одна з 12 одиниць ГПВ з ідентифікатором від 1.1 до 6.2. | *черга* |
| `term.capsule` *(shared:parser)* | капсула | capsule | 30-хвилинний слот доби; доба містить рівно 48 капсул. | *слот*, *півгодинний слот* |
| `term.grid_48` *(shared:parser)* | сітка 48 капсул | 48-capsule grid | Рядок із 48 символів 0/1, де 1 — світло є, 0 — відключення. | *grid_48* |
| `term.interval` *(shared:parser)* | інтервал | interval | Пара часів початку й завершення відключення в межах доби. | — |
| `term.emergency_outage` *(shared:parser)* | аварійне знеструмлення | emergency outage | Незаплановане відключення, що з'являється на табло РЕМ у будь-який час. | *аварійні*, *аварійні відключення* |
| `term.planned_outage` *(shared:parser)* | планове знеструмлення | planned outage | Заплановані ремонтні роботи, опубліковані заздалегідь. | *планові*, *планові роботи* |
| `term.community` *(shared:parser)* | громада | community | Старокостянтинівська міська територіальна громада, код UA68040390000011141. | *територіальна громада*, *ТГ* |
| `term.settlement` *(shared:parser)* | населений пункт | settlement | Місто або село громади з кодом КАТОТТГ. | *н.п.* |
| `term.starostynskyi_okrug` *(shared:parser)* | старостинський округ | starostynskyi okrug | Адміністративна одиниця громади, що об'єднує села. | *округ* |
| `term.administrative_center` *(shared:parser)* | адміністративний центр | administrative center | Головний населений пункт громади — м. Старокостянтинів. | — |
| `term.slice` *(shared:parser)* | зріз | slice | Набір даних на конкретну добу: today, tomorrow або upcoming. | *добовий зріз* |
| `term.contour` *(shared:parser)* | контур | contour | Незалежний виконавець зі своїм кроном, статусом і файлами. | *виконавчий контур* |
| `term.watchdog` *(shared:parser)* | watchdog | watchdog | Годинна перевірка свіжості статусів, що створює Issue при застаріванні. | *сторож*, *вартовий* |
| `term.fixture` *(shared:parser)* | фікстура | fixture | Заморожений знімок першоджерела для детермінованих тестів. | — |
| `term.manifest` *(shared:parser)* | маніфест | manifest | Службовий файл із хешами, часом і версіями всіх наборів. | — |
| `term.event` *(shared:parser)* | подія | event | Один запис про знеструмлення з адресами, часом і станом. | — |
| `term.address` *(shared:parser)* | адреса | address | Вулиця з переліком будинків у межах одного населеного пункту. | — |
| `term.unparsed_notice` *(shared:parser)* | нерозпізнане повідомлення | unparsed notice | Текст ГПВ, який парсер не зміг повністю розібрати; у паблішері ненульове значення блокує рендер нового графіка (§2.6, §4.4 ТЗ). | *unparsed_notice* |
| `term.rollover` *(shared:parser)* | естафета доби | daily rollover | Перехід календарної доби з перенесенням tomorrow → today та прибиранням прострочених прогнозів; виконується незалежно від доступності нових наборів (ТЗ §5). | *естафета*, *ротація*, *опівнічна естафета* |
| `term.publisher` | паблішер | publisher | Окремий автоматизований сервіс, який читає готові дані парсера, перевіряє їх і публікує матеріали в Telegram, Facebook і каналі даних (ТЗ §1.1). | *паблішер SvitloSk* |
| `term.data_feed` | канал даних | data feed | Машиночитний контракт паблішера для майбутнього клієнта — публічні daily.json і meta.json без номерів будинків (ТЗ §4.2). | — |
| `term.material` | матеріал | publication material | Одиниця публікації в конкретному каналі з власним стабільним ключем — пост, фото або файл (ТЗ §1.5). | *матеріал публікації* |
| `term.freeze` | заморожування | freeze | Стан, у якому матеріал, залежний від проблемних даних, не створюється, не редагується і не видаляється; чинна публікація зберігається (ТЗ §1.5, §2.7). | *freeze* |
| `term.first_run` | перший запуск | first run | Контрольований перший запуск паблішера в наявних каналах, коли наявні пости не змінюються, а нові створюються поряд (ТЗ §1.5, §7). | — |
| `term.status_post` | службовий статус-пост | status post | Один редагований пост у каналі зі станом моніторингу; створюється один раз і далі лише редагується (ТЗ §4.1, §4.3.1). | *статус-пост* |
| `term.forecast` | прогноз | forecast | Матеріали на завтра, що публікуються не раніше 12:00 Europe/Kyiv і лише за валідних даних (ТЗ §4.1, §5). | *прогнозні матеріали* |
| `term.run` | запуск | run | Одне виконання паблішера за алгоритмом ТЗ §6.3 з фіксованими датами на старті. | — |
| `term.run_report` | звіт запуску | run report | Структурований звіт одного запуску за схемою RUN_REPORT_v1, без токенів, chat_id і page_id (ТЗ §9.1). | — |
| `term.state_storage` | сховище стану | state storage | Приватний git-репозиторій стану публікацій; стан не зберігається в кеші runner-а, артефактах або цьому публічному репозиторії (ТЗ §10.2, рішення B3). | *сховище стану публікацій* |
| `term.canonical_json` | канонічний JSON | canonical JSON | Серіалізація розібраного JSON із сортуванням ключів, без пробілів і без екранування кирилиці; основа SHA-256 маніфесту (ТЗ §2.4). | — |
| `term.design_package` | дизайн-пакет | design package | Нормативний пакет графіки — docs/06-design/design-package.md разом із design/design.json, assets/, fonts/, MANIFEST.sha256 і golden/. | — |
| `term.golden_reference` | golden-еталони | golden references | Еталонні PNG дизайн-пакета для golden-тестів у межах допуску дизайн-пакета §10. | *еталони*, *golden* |
| `term.community_profile` | профіль громади | community profile | Довідник громади парсера з гілчим main — назви та ID громади, населених пунктів, округів і вулиць (ТЗ §2.1, §2.3). | — |
| `term.journal_cover` | обкладинка «Журнал знеструмлень» | journal cover | Горизонтальна обкладинка каналу у варіантах today і tomorrow за дизайн-пакетом §6. | *обкладинка* |
| `term.alert` | алерт | alert | Службове сповіщення адміністратора про подію за рівнями критичності ТЗ §9.3. | *сповіщення* |
| `term.oblenergo` *(shared:parser)* | обленерго | distribution system operator | АТ «Хмельницькобленерго» — першоджерело даних. | *Хмельницькобленерго* |
| `term.horizon` *(shared:parser)* | горизонт | horizon | Вікно майбутніх планових подій D+2…D+7. | — |
| `term.dataset` | набір | dataset | Один файл контракту парсера — emergency/today, planned/tomorrow, gpv/today тощо (ТЗ §1.5). | — |
| `term.normal_waiting` | штатне очікування | normal waiting | Статус waiting, коли даних ще немає; це не помилка й не підтверджена відсутність відключень (ТЗ §1.5, §2.6). | — |
| `term.data_source` | джерело даних | data source | Готовий контракт парсера в гілці data через Raw (резерв — GitHub Pages) плюс профіль громади з main; паблішер сам дані не збирає (ТЗ §2.1). | — |
| `term.output` | вихід | output | Один із трьох виходів паблішера — Telegram, Facebook або канал даних (ТЗ §1, §4). | — |
| `term.operational_journal` | операційний журнал | operational journal | Добовий агрегат запусків journal/РРРР-ММ-ДД.json у сховищі стану; строк зберігання 14 діб (ТЗ §9.2). | — |
| `term.ci_runner` | раннер | runner | Ефемерне середовище виконання GitHub Actions або погодженого локального запуску; постійний стан у його кеші й артефактах не зберігається (ТЗ §10.2). | *runner* |
| `term.carousel` | карусель | carousel | Пост Facebook із чотирьох карток 1440×1440 — обкладинка каруселі та три сторінки графіка ГПВ по чотири підчерги; окремий альбом на сьогодні і на завтра (ТЗ §4.3, рішення 12.12.2026). | *пост-карусель* |
| `term.carousel_card` | картка каруселі | carousel card | Одне з чотирьох зображень 1440×1440 каруселі ГПВ — обкладинка (з QR) або сторінка з чотирма підчергами в порядку 1.1–2.2, 3.1–4.2, 5.1–6.2. | — |
| `term.day_journal` | журнал доби | day journal | Набір матеріалів про відключення однієї локальної доби; протягом доби відображає поточний стан, після закриття стає незмінним історичним записом. | *журнал знеструмлень* |
| `term.day_log` | журнал подій доби | day log | Накопичувальний запис усіх подій цільової дати, включно з тими, яких уже немає в останньому зрізі; сировина для фіналізації журналу й тижневої статистики. | *журнал подій* |
| `term.forecast_set` | прогнозний набір | forecast set | Набір матеріалів про наступну добу, що з'являється після 12:00 і фізично видаляється в кінці доби. | *прогноз на завтра* |
| `term.forecast_material` | прогнозний матеріал | forecast material | Один матеріал прогнозного набору — обкладинка, фото ГПВ або текст міста чи округу з трейлером «Попередні дані, можливі зміни.». | — |
| `term.unknown_outcome` | невизначений результат | unknown outcome | Стан матеріалу, коли створення обірвалося і невідомо, чи пост існує; сліпий повтор заборонений до ручної звірки. | — |
| `term.stats_digest` | статистичний дайджест | statistical digest | Модуль паблішера, що публікує тижневий і місячний статистичні випуски в наявні Telegram і Facebook; не є окремим каналом доставки. Джерело — аналітика парсера (stats/weekly, stats/monthly), а не журнал доби. | *статистичні дайджести*, *модуль статистичних дайджестів* |
| `term.weekly_digest` | тижневий дайджест | weekly digest | Статистичний випуск за завершений ISO-тиждень (Пн–Нд) у Europe/Kyiv; джерело — stats/weekly парсера, а не журнал доби. | *тижнева статистика* |
| `term.monthly_digest` | місячний дайджест | monthly digest | Статистичний випуск за завершений календарний місяць у Europe/Kyiv; публікується лише за повного замороженого місяця. | *місячна статистика* |

---

## 3. Поля даних

| ID | Українською | English | Визначення |
|---|---|---|---|
| `field.schema_version` *(shared:parser)* | версія схеми | schema version | Версія контракту у форматі MAJOR.MINOR; поточна — 1.0. |
| `field.event_id` *(shared:parser)* | канонічний ідентифікатор події | canonical event ID | Поточний публічний ідентифікатор; змінюється лише при об'єднанні/розділенні, старе значення йде в previous_ids. |
| `field.event_uid` *(shared:parser)* | первинний ідентифікатор події | primary event UID | Незмінний ідентифікатор, присвоєний при першому спостереженні; зберігається назавжди. |
| `field.previous_ids` *(shared:parser)* | попередні ідентифікатори | previous IDs | Історія технічних ключів події для аудиту перейменувань. |
| `field.is_overdue` *(shared:parser)* | прострочено | is overdue | Ознака, що active-подія триває понад прогноз, але ще є на табло. |
| `field.street` *(shared:parser)* | вулиця | street | Повна назва вулиці з типом (напр. «вул. Острозького»); дорівнює full_name профілю. |
| `field.houses` *(shared:parser)* | будинки | houses | Перелік номерів будинків у нормалізованому вигляді. |
| `field.date` *(shared:parser)* | дата зрізу | slice date | Календарна доба YYYY-MM-DD; для upcoming дорівнює null. |
| `field.generated_at` *(shared:parser)* | час формування | generated at | Час останньої реальної зміни вмісту файлу. |
| `field.status` *(shared:parser)* | стан | status | Узагальнений стан зрізу або контуру. |
| `field.contour` *(shared:parser)* | контур | contour | Ідентифікатор контуру, якому належить статус. |
| `field.sha256` *(shared:parser)* | хеш SHA-256 | SHA-256 hash | Хеш канонічного JSON-подання файлу (не байтів із пробілами). |
| `field.material_key` | ключ матеріалу | material key | Стабільний ключ матеріалу — канал, цільова дата, тип, область, категорія й індекс частини; не залежить від часу запуску (ТЗ §6.1). |
| `field.content_hash` | хеш вмісту | content hash | SHA-256 корисного навантаження матеріалу; підпис фото хешується окремо (ТЗ §6.2). |
| `field.remote_id` | віддалений ідентифікатор | remote ID | Telegram message_id або Facebook post_id у стані матеріалу (STATE_v2). |
| `field.message_id` | ідентифікатор повідомлення | message ID | ID повідомлення Telegram; записується в стан лише після підтвердженого створення (ТЗ §4.1). |
| `field.post_id` | ідентифікатор поста | post ID | ID поста Facebook з відповіді photos; саме post_id, не id об'єкта фото (ТЗ §4.3.3). |
| `field.target_date` | цільова дата | target date | Локальна дата Europe/Kyiv, до якої належить матеріал — today або tomorrow; null для постійних службових матеріалів (ТЗ §1.5, STATE_v2). |
| `field.cover_published_date` | дата опублікованої обкладинки доби | cover published date | Дата доби, для якої обкладинку вже успішно опубліковано; саме вона визначає потребу в обкладинці (ТЗ §4.1, §6.2). |
| `field.last_rotation_date` | дата останньої естафети доби | last rollover date | Дата останнього виконаного переносу tomorrow → today; забезпечує ідемпотентність естафети доби (ТЗ §5, §6.2). |
| `field.design_version` | версія дизайну | design version | Версія дизайн-пакета у форматі major.minor, з якою зрендерено зображення (ТЗ §6.2; дизайн-пакет §12). |
| `field.render_created_at` | фіксований час версії зображення | fixed render timestamp | Час створення версії зображення у форматі ДД.ММ.РРРР, ГГ:ХХ; входить у системний ID і фіксується до заміни зображення. |
| `field.run_id` | ідентифікатор запуску | run ID | Унікальний ідентифікатор запуску у звіті (RUN_REPORT_v1); фігурує в алертах. |
| `field.full_name` *(shared:parser)* | повна назва | full name | У профілі — назва вулиці з типом; у виході відповідає полю street. |
| `field.houses_display` | готові рядки будинків | houses display | Готове подання номерів будинків із події парсера, публікується без перерахунку, сортування чи зміни написання; порожнє — лише назва вулиці (ТЗ §2.3, §3.5). |
| `field.settlement_id` | ідентифікатор населеного пункту | settlement ID | Код КАТОТТГ населеного пункту з territory події (UA плюс 17 цифр); основний ID для узгодження з профілем громади (ТЗ §2.3). |
| `field.okrug_id` | ідентифікатор округу | okrug ID | ID старостинського округу з territory події за наявності (ТЗ §2.3). |
| `field.okrug_name` | назва округу | okrug name | Назва старостинського округу з territory події за наявності (ТЗ §2.3). |
| `field.community_id` | ідентифікатор громади | community ID | Код КАТОТТГ громади UA68040390000011141 — поле профілю громади та territory події (ТЗ §2.3, §3.1). |
| `field.starts_at` | повний час початку події | event start time | RFC 3339 час початку події з джерела зі зміщенням, без обрізання до меж цільової доби (ТЗ §4.2). |
| `field.ends_at` | повний час кінця події | event end time | RFC 3339 час кінця події з джерела або null для відкритого інтервалу до відновлення (ТЗ §2.3, §4.2). |
| `field.resolved_at` | час завершення події | event resolution time | Час завершення події джерела; обов’язковий для станів completed, restored, canceled (ТЗ §2.3). |
| `field.material_previous_ids` | попередні ID матеріалу | previous material IDs | Історичні remote ID матеріалу в STATE (поле previous_ids) для повторних спроб видалення й аудиту (STATE_v2). |
| `field.last_successful_runs` | останні успішні запуски | last successful runs | Час останнього успіху за виходом і набором у стані паблішера (STATE_v2.last_successful_runs, ТЗ §6.2). |
| `term.material_key` | ключ матеріалу | material key | Стабільний ідентифікатор матеріалу в памʼяті станів; не залежить від часу запуску і не змінюється при перестворенні поста. |
| `term.material_role` | роль матеріалу | material role | Тип матеріалу в межах каналу — cover, gpv, city, okrug, summary, monitor_status, daily_contract. |
| `term.material_state` | стан матеріалу | material state | Операційний стан матеріалу в памʼяті — active, frozen, pending_replace, cleanup_pending, unknown_outcome, archived, abandoned. |
| `term.target_date` | цільова дата | target date | Локальна дата Europe/Kyiv, до якої належить матеріал — сьогодні або завтра. |

---

## 4. Enum-набори

Значення enum **не перекладаються** в даних; українська колонка — лише для відображення.

### `enum.event.state` *(shared:parser)* — стан події / event state

Життєвий цикл адресної події.

| Значення | Українською | English |
|---|---|---|
| `upcoming` | заплановано | upcoming |
| `active` | триває | active |
| `completed` | завершено | completed |
| `restored` | відновлено достроково | restored |
| `canceled` | скасовано | canceled |

### `enum.slice.status` *(shared:parser)* — стан зрізу / slice status

Стан добового зрізу адресних даних.

| Значення | Українською | English |
|---|---|---|
| `ok` | успішно | ok |
| `waiting` | очікується | waiting |
| `stale` | застаріло | stale |
| `canceled` | скасовано | canceled |
| `error` | помилка | error |

### `enum.contour.status` *(shared:parser)* — стан контуру / contour status

Узагальнений стан виконавчого контуру.

| Значення | Українською | English |
|---|---|---|
| `ok` | норма | ok |
| `degraded` | затримка | degraded |
| `attention` | увага | attention |
| `error` | помилка | error |

### `enum.gpv.status` *(shared:parser)* — стан ГПВ / GPV status

Стан публікації графіка на цільову добу.

| Значення | Українською | English |
|---|---|---|
| `waiting` | очікується | waiting |
| `initial` | початковий | initial |
| `updated` | оновлено | updated |
| `canceled` | скасовано | canceled |
| `expired` | прострочено | expired |

### `enum.address_status` *(shared:parser)* — стан адреси / address status

Рівень довіри до нормалізованої адреси.

| Значення | Українською | English |
|---|---|---|
| `verified` | підтверджено | verified |
| `unverified_street` | непідтверджена вулиця | unverified street |
| `ambiguous_range` | неоднозначний діапазон | ambiguous range |
| `moved` | перенесено | moved |

### `enum.subqueue_id` *(shared:parser)* — ідентифікатор підчерги / subqueue identifier

Канонічний ідентифікатор однієї з 12 підчерг ГПВ.

| Значення | Українською | English |
|---|---|---|
| `1.1` | підчерга 1.1 | subqueue 1.1 |
| `1.2` | підчерга 1.2 | subqueue 1.2 |
| `2.1` | підчерга 2.1 | subqueue 2.1 |
| `2.2` | підчерга 2.2 | subqueue 2.2 |
| `3.1` | підчерга 3.1 | subqueue 3.1 |
| `3.2` | підчерга 3.2 | subqueue 3.2 |
| `4.1` | підчерга 4.1 | subqueue 4.1 |
| `4.2` | підчерга 4.2 | subqueue 4.2 |
| `5.1` | підчерга 5.1 | subqueue 5.1 |
| `5.2` | підчерга 5.2 | subqueue 5.2 |
| `6.1` | підчерга 6.1 | subqueue 6.1 |
| `6.2` | підчерга 6.2 | subqueue 6.2 |

### `enum.run.mode` — режим запуску / run mode

Фіксований перелік режимів запуску паблішера; інших значень немає (ТЗ §9.1, RUN_REPORT_v1).

| Значення | Українською | English |
|---|---|---|
| `full` | повний запуск | full run |
| `dry-run` | пробний запуск без запису в канали й без зміни стану | dry run without channel writes or state changes |
| `event` | подієвий запуск | event run |
| `fallback` | резервний запуск | fallback run |
| `rollover` | естафета доби | daily rollover |
| `telegram-only` | лише Telegram | Telegram only |
| `facebook-only` | лише Facebook | Facebook only |
| `feed-only` | лише канал даних | data feed only |
| `graphic-only` | лише графіка | graphics only |

### `enum.run.result` — результат запуску / run result

Підсумок запуску за критеріями ТЗ §9.1.

| Значення | Українською | English |
|---|---|---|
| `ok` | успішно | ok |
| `partial` | частково | partial |
| `failed` | невдача | failed |

### `enum.material.state` — операційний стан матеріалу / material operational state

Операційний стан запису матеріалу в стані публікацій (ТЗ §6.2, STATE_v2.op_state).

| Значення | Українською | English |
|---|---|---|
| `active` | активний | active |
| `pending_replace` | очікує заміни | pending replacement |
| `cleanup_pending` | очікує очищення | pending cleanup |
| `unknown_outcome` | невідомий результат | unknown outcome |
| `frozen` | заморожено | frozen |
| `archived` | заархівовано | archived |
| `abandoned` | покинуто | abandoned |

### `enum.material.role` — роль матеріалу / material role

Функціональна роль матеріалу в каналі (STATE_v2.material.role).

| Значення | Українською | English |
|---|---|---|
| `cover` | обкладинка | cover |
| `summary` | підсумок по громаді або зведений пост | community summary |
| `city` | пост міста | city post |
| `okrug` | пост округу | okrug post |
| `gpv` | графік ГПВ | GPV graphic |
| `monitor_status` | службовий статус-пост | status post |
| `digest` | зведений пост Facebook | Facebook digest post |
| `daily_contract` | щоденний контракт каналу даних | daily data contract |

### `enum.output.channel` — вихід (канал) / output channel

Вихід паблішера, до якого належить матеріал (STATE_v2.material.channel).

| Значення | Українською | English |
|---|---|---|
| `telegram` | Telegram | Telegram |
| `facebook` | Facebook | Facebook |
| `feed` | канал даних | data feed |

### `enum.feed.status` — статус файла каналу даних / data feed file status

Верхній статус daily.json (DATA_FEED_DAILY_v1).

| Значення | Українською | English |
|---|---|---|
| `ok` | сформовано з підтвердженого зрізу | built from a confirmed slice |
| `stale` | застаріло за датою | stale by date |

### `enum.feed.today_status` — статус дня today у каналі даних / today status in the data feed

Статус першого дня daily.json (DATA_FEED_DAILY_v1 $defs today).

| Значення | Українською | English |
|---|---|---|
| `ready` | готово | ready |
| `stale` | застаріло | stale |

### `enum.feed.tomorrow_status` — статус дня tomorrow у каналі даних / tomorrow status in the data feed

Статус другого дня daily.json (DATA_FEED_DAILY_v1 $defs tomorrow).

| Значення | Українською | English |
|---|---|---|
| `ready` | готово | ready |
| `waiting` | очікується | waiting |
| `unavailable` | недоступно | unavailable |

### `enum.feed.time_status` — статус часу події в каналі даних / event time status in the data feed

Чи відомий кінець події у daily.json (DATA_FEED_DAILY_v1 $defs event).

| Значення | Українською | English |
|---|---|---|
| `scheduled` | заплановано | scheduled |
| `until_restored` | до відновлення | until restored |

### `enum.event.kind` — тип події / event type

Вихідне поле kind події парсера без перейменування (ТЗ §2.3; у каналі даних — поле type).

| Значення | Українською | English |
|---|---|---|
| `emergency` | аварійне | emergency |
| `planned` | планове | planned |

### `enum.settlement.unit_type` — тип одиниці території / territory unit type

Значення territory.unit_type події джерела та locality.type у каналі даних, без вигадування власних значень (ТЗ §2.3, §4.2).

| Значення | Українською | English |
|---|---|---|
| `administrative_center` | адміністративний центр | administrative center |
| `starostynskyi_okrug` | старостинський округ | starostynskyi okrug |

### `enum.change_type` *(shared:parser)* — тип зміни / change type

Класифікація змін у межах події.

| Значення | Українською | English |
|---|---|---|
| `added` | додано | added |
| `time_changed` | змінено час | time changed |
| `addresses_changed` | змінено адреси | addresses changed |
| `state_changed` | змінено стан | state changed |
| `restored` | відновлено | restored |
| `canceled` | скасовано | canceled |
| `rescheduled` | перенесено | rescheduled |

### `enum.source_state` *(shared:parser)* — стан джерела / source state

Результат останнього звернення до першоджерела.

| Значення | Українською | English |
|---|---|---|
| `ok` | успішно | ok |
| `empty` | порожньо | empty |
| `blocked` | заблоковано | blocked |
| `layout_changed` | змінено верстку | layout changed |
| `http_error` | помилка HTTP | HTTP error |
| `maintenance` | технічні роботи | maintenance |

---

## 5. Набори даних

| ID | Українською | English | Визначення | Шляхи |
|---|---|---|---|---|
| `dataset.emergency` *(shared:parser)* | аварійні знеструмлення | emergency outages | Адресний набір аварійних подій. | `data/emergency/today.json, data/emergency/tomorrow.json` |
| `dataset.planned` *(shared:parser)* | планові знеструмлення | planned outages | Адресний набір планових робіт. | `data/planned/today.json, data/planned/tomorrow.json, data/planned/upcoming.json` |
| `dataset.gpv` *(shared:parser)* | ГПВ | GPV dataset | Набір графіків для 12 підчерг. | `data/gpv/today.json, data/gpv/tomorrow.json` |
| `dataset.status` *(shared:parser)* | статуси контурів | contour statuses | Суверенні файли стану кожного контуру. | `data/status/` |
| `dataset.manifest` *(shared:parser)* | маніфест | manifest | Зведений індекс наборів із хешами. | `data/manifest.json` |
| `dataset.reference` *(shared:parser)* | довідники | reference data | Профіль громади, правила адрес і виключення. | `data/reference/` |
| `dataset.daily_feed` | файл каналу даних daily.json | daily.json data feed file | Публічний щоденний файл каналу даних за схемою DATA_FEED_DAILY_v1 (ТЗ §4.2). | `data/daily.json` |
| `dataset.feed_meta` | метадані каналу даних meta.json | data feed metadata meta.json | Службовий файл метаданих поруч із daily.json за схемою DATA_FEED_META_v2 — heartbeat, сума опублікованих байтів daily.json, результат запуску й політика свіжості (ADR-0005). | `data/meta.json` |
| `dataset.status_page` | сторінка статусу | status page | Генерований статичний HTML-звіт status/index.html у власному репозиторії паблішера (ТЗ §9.4). | `status/index.html` |
| `dataset.stats` *(shared:parser)* | аналітика відключень | outage analytics | Похідні добові та тижневі зведення з наявних архівів. | `data/stats/, data/archive/stats/` |
| `dataset.subqueues` *(shared:parser)* | довідник підчерг | subqueue directory | Ізольований довідник «адреса → підчерга» і журнал змін. | `data/subqueues/, data/status/subqueues-sync.json, data/status/subqueues-review.json, data/status/subqueues-excluded.json` |

---

## 6. Процеси

| ID | Українською | English | Визначення |
|---|---|---|---|
| `process.rollover` *(shared:parser)* | естафета доби | daily rollover | Щоденний перехід близько 00:05 Europe/Kyiv — перенос tomorrow → today у стані матеріалів, прибирання прострочених прогнозів і очищення журналів (ТЗ §5). |
| `process.feed_publication` | публікація каналу даних | data feed publication | Атомарна публікація daily.json і meta.json — спочатку daily.json, потім метадані з хешем опублікованих байтів (ТЗ §4.2). |
| `term.day_close` | закриття доби | day close | Остання фаза циклу доби — фіналізація журналу за журналом подій, видалення прогнозного набору і службового статус-поста, створення журналу нової доби. |
| `term.fail_closed` | fail-closed | fail-closed | Правило — за сумнівних даних паблішер нічого не публікує й не видаляє, а не показує «відключень немає». |
| `term.feed_freshness` | свіжість каналу даних | feed freshness | Вік даних у meta.json; перевищення stale_after_minutes вважається аварією. |
| `term.render_determinism` | детермінізм рендера | render determinism | Вимога — ті самі дані, той самий час створення і та сама версія дизайну дають ідентичний файл зображення. |

---

## 8. Як змінити термінологію

1. Змінити `terminology/terms.yaml` (єдине джерело істини).
2. Оновити цей файл генератором (`python tools/term_render.py --write`).
3. Оновити документи, схеми й код, які використовують термін.
4. Для застарілого терміна — `status: deprecated` + `replaced_by`, а не видалення.
5. Прогнати `python tools/term_lint.py`.

---

## 9. Підготовка до двомовної специфікації

Зараз документи ведуться українською. Реєстр уже містить англійські назви й визначення,
тому в майбутньому переклад не потребуватиме перейменувань у коді чи даних.

Рекомендований конвеєр (окремий етап, не зараз):

```text
docs/*.md  →  po4a/gettext (.pot)  →  uk.po / en.po  →  docs/uk/*.md, docs/en/*.md
```

Не перекладаються: `id`, enum-значення, ключі JSON, шляхи, назви процесів.
