# Довідник командного рядка

> **Статус:** `implemented` · **Реалізовано:** синтаксис, приклади, коди виходу · **ADR:** ADR-0001 · **Оновлено:** 2026-12-17

Синтаксис і приклади викликів. **Семантика режимів, прапорців і кодів виходу —
в [modes-and-flags](../03-operations/modes-and-flags.md)** (одна норма — одне
місце); змінні середовища — у [configuration](configuration.md); операторські
процедури — у [runbook](../03-operations/runbook.md).

## 1. Синтаксис

```bash
uv run python -m publisher.cli <режим> [опції]
uv run python -m publisher.cli state dump [--state-dir <каталог>]
uv run python -m publisher.cli status        # заглушка, код виходу 2
```

Режим обовʼязковий; перелік фіксований (`REQ-OPS-001`). Опції приймають лише
робочі режими; заглушки їх не мають.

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
| 0 | запуск `ok` або `partial`; `state dump` успішний |
| 1 | `result: failed`, очікувана помилка (`PublisherError`), нечитабельна памʼять |
| 2 | заглушка режиму або помилка розбору аргументів |
| 3 | інший запуск тримає файл-лок `run.lock.json` у каталозі стану |

`partial` навмисно повертає 0: сигнал про неповноту — у звіті й алерті, не в коді.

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

## 6. Вимоги

- `REQ-OPS-001` — фіксований перелік режимів і поведінка заглушок.
- `REQ-OPS-005` — стабільні коди виходу.
- `REQ-OPS-009` — файл-лок запуску й код виходу 3.
