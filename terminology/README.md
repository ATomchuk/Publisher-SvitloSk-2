# Термінологія

Машинний реєстр термінів проєкту та правила найменування. Механізм адаптовано
з сусіднього Parser-SvitloSk-2 (`terminology/` там) — спільні терміни двох
проєктів навмисно мають однакові `id` і переклади, щоб екосистема не дрейфувала.

| Файл | Призначення |
|---|---|
| [`terms.yaml`](terms.yaml) | Канонічний реєстр: ID, uk/en, визначення, аліаси, enum-и |
| [`terms.schema.json`](terms.schema.json) | JSON Schema для валідації реєстру |
| [`naming-rules.md`](naming-rules.md) | Правила найменування файлів, процесів, полів і enum-ів |

Похідний людський довідник — [`docs/terminology.md`](../docs/terminology.md)
(генерується з реєстру, не редагується вручну).

## Швидкі правила

- `id` — незмінний ASCII-ключ; перекладаються лише `uk`/`en`.
- Зовнішні ID у даних парсера — `kebab-case` (`gpv-today`), код — `snake_case` (`run_gpv_today`).
- Enum-значення в даних і CLI-режими — англійські (`snake_case`, режими запуску — із дефісом за ТЗ §9.1) і ніколи не перекладаються.
- Один концепт — один ID; спільні з парсером терміни позначено `notes: "shared:parser — …"`, їхні `uk`/`en`/аліаси не редагуються без синхронної зміни в парсері.
- Застаріле — `status: deprecated` + `replaced_by`, а не видалення.

## Валідація

```bash
python tools/term_lint.py                # реєстр ↔ схеми, deprecated, code_refs/data_paths
python tools/term_render.py --check      # docs/terminology.md актуальний?
python tools/term_lint.py --check-upstream  # опційно (потрібна мережа): спільні терміни ↔ Parser
```

Залежності інструментів (PyYAML, jsonschema) — лише dev, фіксуються
lock-файлом проєкта на етапі каркаса (ТЗ §10.1); у runtime паблішера вони не входять.
