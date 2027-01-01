# Знімок схем парсера

Локальні копії схем контракту `Parser-SvitloSk-2` (гілка `main`, каталог
`schemas/`), зафіксовані `CONTRACT.lock.yml`.

- `manifest.schema.json`
- `address-slice.schema.json`
- `gpv-slice.schema.json`
- `community-profile.schema.json`
- `status.schema.json`
- `stats-weekly.schema.json`
- `stats-monthly.schema.json`
- `subqueue-tree.schema.json`
- `subqueue-changes.schema.json`

Джерело: `https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/main/schemas/`

`stats-weekly` і `stats-monthly` використовує `stats_source.py` для
статистичних дайджестів; `subqueue-tree.schema.json` — опційне збагачення
каналу дисплея у `source.py`; `subqueue-changes.schema.json` перевіряє
`subqueue_changes_source.py` для автопостів про масові зміни підчерг.

Правила оновлення, формат лока й перевірки дрейфу — у [CONTRACT.md](CONTRACT.md).
Коротко: `python tools/sync_parser_contract.py --write` (оновлення),
`--local-only` (CI), `--check` (щоденний drift-чек). Руками файли не
редагуються: джерело правди — репозиторій парсера.
