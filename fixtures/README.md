# Фікстури для тестів

Знімок живих даних `Parser-SvitloSk-2` і похідні від нього синтетичні варіанти.
Згенеровано: `2026-12-11T11:20:47+02:00` · маніфест `schema_version` = `1.0`

Оновлення: `python tools/snapshot_fixtures.py`. SHA нижче — **канонічний** SHA-256
(алгоритм §2.4 ТЗ), не хеш файла на диску.

| Файл | Джерело | Канонічний SHA-256 | Призначення |
|---|---|---|---|
| `manifest.json` | `data/manifest.json` | `56731270fada5aad81427803…` | реальний маніфест |
| `emergency-today.json` | `data/emergency/today.json` | `cf9ac3a16264de956043f515…` | статус ok |
| `emergency-tomorrow.json` | `data/emergency/tomorrow.json` | `d7d974199f18a7f5610565b0…` | статус ok |
| `planned-today.json` | `data/planned/today.json` | `c1b2e54a5acfe917f557cd90…` | статус ok |
| `planned-tomorrow.json` | `data/planned/tomorrow.json` | `eca83ce2742f5b73bc1380d5…` | статус ok |
| `gpv-today.json` | `data/gpv/today.json` | `b758e822b156677a6611e758…` | статус ok |
| `gpv-tomorrow.json` | `data/gpv/tomorrow.json` | `8f18255a4f4ef22f9e1c65bb…` | статус waiting |
| `community-profile.json` | `main/data/reference/community-profile.json` | `d3599629fa5a2d85b6cb5dc7…` | довідник громади |
| `synthetic-address-empty-ok.json` | `похідна від planned/today` | `2abc09aafd4cda672779a4d3…` | порожній валідний зріз: відсутність подій лише за ok |
| `synthetic-address-waiting.json` | `похідна від planned/today` | `946f853238fb5a522ae24745…` | штатне очікування: НЕ означає відсутність відключень |
| `synthetic-address-canceled-with-active.json` | `похідна від planned/today` | `c3b2c04c5b6f0e1bc9f77c44…` | зріз canceled, але всередині є active — публікація заборонена, алерт високого рівня |
| `synthetic-address-overdue-open.json` | `похідна від planned/today` | `7fd8517b7016eb67761851c6…` | is_overdue: true + ends_at: null → 'до відновлення' |
| `synthetic-gpv-waiting.json` | `похідна від gpv/today` | `5775ade9ca34f79227650316…` | технічна заглушка: 12 підчерг, grid_48 = 48 одиниць, intervals [] |
| `synthetic-gpv-unparsed-notice.json` | `похідна від gpv/today` | `1034fa756195170e169170ed…` | unparsed_notice != null → відмова від рендера, алерт високого рівня |
| `synthetic-gpv-seven-periods.json` | `похідна від gpv/today` | `e3681a7571b90043b4b932a4…` | 7 періодів на підчергу → відмова від генерації, чинне фото лишається |
| `synthetic-gpv-full-day-outage.json` | `похідна від gpv/today` | `04be3e59b41d33b0b336bbec…` | 48 нулів → «світла немає цілу добу», −24 год; заборонено показувати «Без відключень» |
| `synthetic-manifest-bad-sha.json` | `похідна від manifest.json` | `10b5656e00cb76045e08b5ea…` | SHA одного набору підмінено → freeze + алерт критичного рівня |

## Атрибуція

Реальні файли — це опубліковані артефакти `Parser-SvitloSk-2` (гілка `data`, профіль з `main`).
Синтетичні варіанти отримані детермінованою модифікацією реальних і не є даними парсера.
Перед прийманням фікстури перевіряються на актуальність проти живого маніфесту.
