# Шрифти дизайн-пакету SvitloSk

Статус: **укомплектовано** (08.12.2026).

Паблішер не використовує системні шрифти — рендер має бути однаковим локально, на GitHub Actions і в будь-якого розробника.

## Встановлені файли

| Родина | Файл | Вага | Ліцензія |
|---|---|---|---|
| Roboto | `Roboto-Medium.ttf` | 500 | OFL-1.1 |
| Roboto | `Roboto-Bold.ttf` | 700 | OFL-1.1 |
| Roboto | `Roboto-Black.ttf` | 900 | OFL-1.1 |
| Open Sans | `OpenSans-Regular.ttf` | 400 | OFL-1.1 |
| Open Sans | `OpenSans-SemiBold.ttf` | 600 | OFL-1.1 |
| Open Sans | `OpenSans-Bold.ttf` | 700 | OFL-1.1 |
| Open Sans | `OpenSans-ExtraBold.ttf` | 800 | OFL-1.1 |

Ліцензійні тексти: `licenses/Roboto-OFL-1.1.txt`, `licenses/OpenSans-OFL-1.1.txt`.

Використовуються **статичні** файли конкретних ваг (не варіативні), щоб результат не залежав від налаштування осі `wght`.

## Перевірка покриття

Усі сім файлів перевірено читанням таблиці `cmap`: присутні `ґ`, `ї`, `є`, `і`, апосторф `’` (U+2019), en dash `–`, типографський мінус `−`, середня крапка `·`, а також латиниця для `SvitloSk`.

Якщо колись знадобиться перевірити новий файл, достатньо переконатися, що в ньому є ці символи — інакше кирилиця в макеті «попливе».

## Контрольні суми

SHA-256 кожного файлу внесено в `design/MANIFEST.sha256`. Паблішер звіряє їх перед рендером: підміна шрифту без зміни `design_version` неможлива.

## Якщо шрифт треба оновити

1. Замінити файл у цьому каталозі (не змінюючи імені).
2. Перерахувати SHA-256 і оновити `design/MANIFEST.sha256`.
3. Підвищити `design_version` у `design/design.json` і в `DESIGN_PACKAGE_SvitloSk_v1.md`.
4. Перегенерувати еталонні PNG і оновити їх у фікстурах тестів.

## Джерела

- Roboto: <https://fonts.google.com/specimen/Roboto>
- Open Sans: <https://fonts.google.com/specimen/Open+Sans>
