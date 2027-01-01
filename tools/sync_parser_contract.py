"""Parser contract snapshot, lock and drift check (ADR-0008).

The publisher depends on the parser **contract**, not on its code: the manifest,
the JSON schemas and the canonical SHA-256 rules. This tool keeps a pinned
snapshot of the schemas the publisher validates against, a lock with their
hashes and the parser commit, and compares that snapshot with the live parser
repository.

Modes::

    python tools/sync_parser_contract.py --write       # refresh snapshot + lock
    python tools/sync_parser_contract.py --check       # snapshot vs live parser
    python tools/sync_parser_contract.py --local-only  # snapshot vs lock (offline)

Exit codes: 0 ok, 1 drift/mismatch, 2 the check could not be performed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    print("sync_parser_contract: PyYAML is required (uv sync --frozen)")
    raise SystemExit(2) from None

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_DIR = ROOT / "schemas" / "parser"
LOCK_PATH = CONTRACT_DIR / "CONTRACT.lock.yml"
PARSER_REPO = "ATomchuk/Parser-SvitloSk-2"
SCHEMA_REF = "main"
MANIFEST_BRANCH = "data"
MANIFEST_PATH = "data/manifest.json"
SUPPORTED_MAJOR = 1
LOCK_VERSION = 1
#: Remote path in the parser repository -> file name in the local snapshot.
VENDORED: dict[str, str] = {
    "schemas/manifest.schema.json": "manifest.schema.json",
    "schemas/address-slice.schema.json": "address-slice.schema.json",
    "schemas/gpv-slice.schema.json": "gpv-slice.schema.json",
    "schemas/community-profile.schema.json": "community-profile.schema.json",
    "schemas/status.schema.json": "status.schema.json",
    "schemas/stats-weekly.schema.json": "stats-weekly.schema.json",
    "schemas/stats-monthly.schema.json": "stats-monthly.schema.json",
    "schemas/subqueue-tree.schema.json": "subqueue-tree.schema.json",
    "schemas/subqueue-changes.schema.json": "subqueue-changes.schema.json",
}

RAW_URL = "https://raw.githubusercontent.com/{repo}/{ref}/{path}"
COMMIT_URL = "https://api.github.com/repos/{repo}/commits/{ref}"
ISSUES_URL = "https://api.github.com/repos/{repo}/issues"
TELEGRAM_BASE = "https://api.telegram.org/bot"
DRIFT_ISSUE_TITLE = "Дрейф контракту парсера (ADR-0008)"
DRIFT_ISSUE_MARKER = "<!-- parser-contract-drift -->"


def sha256(data: bytes) -> str:
    """Hex SHA-256 of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def fetch_bytes(url: str) -> bytes:
    """GET raw bytes from a public URL."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "publisher-svitlosk2-parser-contract"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed hosts
        return bytes(response.read())


def fetch_json(url: str) -> dict[str, Any]:
    """GET and parse a JSON object."""
    payload = json.loads(fetch_bytes(url).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("response is not a JSON object")
    return payload


def remote_commit(repo: str = PARSER_REPO, ref: str = SCHEMA_REF) -> str:
    """Current commit SHA of the parser schema branch."""
    payload = fetch_json(COMMIT_URL.format(repo=repo, ref=ref))
    commit = payload.get("sha")
    if not isinstance(commit, str) or not commit:
        raise ValueError("parser commit sha is missing")
    return commit


def fetch_remote_schemas(repo: str = PARSER_REPO, ref: str = SCHEMA_REF) -> dict[str, bytes]:
    """Fetch every vendored schema from the parser repository."""
    return {
        remote_path: fetch_bytes(RAW_URL.format(repo=repo, ref=ref, path=remote_path))
        for remote_path in VENDORED
    }


def load_lock(path: Path = LOCK_PATH) -> dict[str, Any]:
    """Load the contract lock (raises on unreadable or malformed content)."""
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("lock is not a mapping")
    return loaded


def build_lock(
    *,
    commit: str,
    fetched_at: datetime,
    remote_files: dict[str, bytes],
    manifest: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compose the lock document from fetched remote content."""
    manifest_version = None
    if isinstance(manifest, dict):
        manifest_version = manifest.get("schema_version")
    return {
        "version": LOCK_VERSION,
        "source": {
            "repo": PARSER_REPO,
            "schema_ref": SCHEMA_REF,
            "commit": commit,
            "fetched_at": fetched_at.astimezone(UTC).isoformat(),
        },
        "manifest": {
            "branch": MANIFEST_BRANCH,
            "path": MANIFEST_PATH,
            "schema_version": str(manifest_version) if manifest_version is not None else None,
            "supported_major": SUPPORTED_MAJOR,
        },
        "files": [
            {
                "path": remote_path,
                "local": local_name,
                "sha256": sha256(remote_files[remote_path]),
            }
            for remote_path, local_name in VENDORED.items()
        ],
    }


def lock_files(lock: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index lock file entries by remote path."""
    entries = lock.get("files")
    if not isinstance(entries, list):
        return {}
    return {
        str(entry.get("path")): entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("path")
    }


def compare_local(lock: dict[str, Any], contract_dir: Path = CONTRACT_DIR) -> list[str]:
    """Compare the local snapshot with the lock; returns mismatch descriptions."""
    problems: list[str] = []
    entries = lock_files(lock)
    missing = sorted(set(VENDORED) - set(entries))
    for remote_path in missing:
        problems.append(f"lock: немає запису для {remote_path}")
    for entry in entries.values():
        local_name = str(entry.get("local", ""))
        expected = str(entry.get("sha256", ""))
        path = contract_dir / local_name
        if not path.exists():
            problems.append(f"snapshot: файл відсутній -> {local_name}")
            continue
        actual = sha256(path.read_bytes())
        if actual != expected:
            problems.append(
                f"snapshot: хеш не збігається -> {local_name} "
                f"(lock {expected[:12]}…, локально {actual[:12]}…)"
            )
    return problems


def compare_remote(lock: dict[str, Any], remote_files: dict[str, bytes]) -> list[str]:
    """Compare the live parser schemas with the locked snapshot."""
    problems: list[str] = []
    entries = lock_files(lock)
    for remote_path in VENDORED:
        entry = entries.get(remote_path)
        if entry is None:
            problems.append(f"drift: lock не містить {remote_path}")
            continue
        data = remote_files.get(remote_path)
        if data is None:
            problems.append(f"drift: не вдалося завантажити {remote_path}")
            continue
        expected = str(entry.get("sha256", ""))
        actual = sha256(data)
        if actual != expected:
            problems.append(
                f"drift: парсер змінив {remote_path} (lock {expected[:12]}…, парсер {actual[:12]}…)"
            )
    return problems


def manifest_problems(lock: dict[str, Any], manifest: dict[str, Any]) -> list[str]:
    """Check the live manifest against the locked contract expectations."""
    problems: list[str] = []
    expected_version = None
    manifest_lock = lock.get("manifest")
    if isinstance(manifest_lock, dict):
        expected_version = manifest_lock.get("schema_version")
    actual_version = manifest.get("schema_version")
    if expected_version is not None and str(actual_version) != str(expected_version):
        problems.append(
            f"manifest: schema_version {actual_version!r} != зафіксованого {expected_version!r}"
        )
    contract = manifest.get("data_contract")
    if isinstance(contract, dict):
        major = contract.get("major")
        if major is not None and int(major) != SUPPORTED_MAJOR:
            problems.append(
                f"manifest: data_contract.major={major} не підтримується "
                f"(підтримується {SUPPORTED_MAJOR})"
            )
    return problems


def write_snapshot(remote_files: dict[str, bytes], *, contract_dir: Path = CONTRACT_DIR) -> None:
    """Write the fetched schemas into the snapshot directory."""
    contract_dir.mkdir(parents=True, exist_ok=True)
    for remote_path, local_name in VENDORED.items():
        (contract_dir / local_name).write_bytes(remote_files[remote_path])


def build_drift_issue_body(
    problems: list[str],
    *,
    parser_commit: str = "",
    locked_commit: str = "",
) -> str:
    """Compose a markdown body for a deduplicated drift GitHub issue."""
    lines = [
        DRIFT_ISSUE_MARKER,
        "Щоденна перевірка `parser-contract-drift.yml` виявила розбіжність контракту парсера.",
    ]
    if parser_commit or locked_commit:
        lines.append(
            f"Коміт парсера: `{parser_commit[:12] or '?'}` · зафіксовано в локу: "
            f"`{locked_commit[:12] or '?'}`."
        )
    lines.append("")
    lines.append("### Розбіжності")
    for problem in problems:
        lines.append(f"- {problem}")
    lines.append("")
    lines.append("### Що робити")
    lines.append("1. Перевірити зміни схем у `Parser-SvitloSk-2`.")
    lines.append(
        "2. Якщо зміни очікувані — оновити знімок і лок: "
        "`uv run python tools/sync_parser_contract.py --write`."
    )
    lines.append("")
    lines.append(
        "Публікації не заблоковані: паблішер продовжує використовувати зафіксований знімок."
    )
    return "\n".join(lines)


def ensure_drift_issue(
    repo: str,
    token: str,
    problems: list[str],
    *,
    parser_commit: str = "",
    locked_commit: str = "",
) -> str:
    """Open a drift GitHub issue unless one is already open (best-effort)."""
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "publisher-svitlosk2-parser-contract",
    }
    base_url = ISSUES_URL.format(repo=repo)
    try:
        list_req = urllib.request.Request(f"{base_url}?state=open&per_page=50", headers=headers)
        with urllib.request.urlopen(list_req, timeout=20) as response:  # noqa: S310 - fixed API host
            items = json.loads(response.read().decode("utf-8"))
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict) or "pull_request" in item:
                    continue
                if item.get("title") == DRIFT_ISSUE_TITLE or DRIFT_ISSUE_MARKER in str(
                    item.get("body") or ""
                ):
                    return "existing"
        body = json.dumps(
            {
                "title": DRIFT_ISSUE_TITLE,
                "body": build_drift_issue_body(
                    problems,
                    parser_commit=parser_commit,
                    locked_commit=locked_commit,
                ),
            }
        ).encode("utf-8")
        create_req = urllib.request.Request(
            base_url,
            data=body,
            headers={**headers, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(create_req, timeout=20):  # noqa: S310 - fixed API host
            return "created"
    except Exception:
        return "failed"


def build_drift_alert_text(problems: list[str]) -> str:
    """Plain-text admin Telegram message for parser contract drift."""
    lines = [
        "SvitloSk паблішер — ДРЕЙФ КОНТРАКТУ ПАРСЕРА",
        f"Виявлено розбіжності ({len(problems)}):",
    ]
    for problem in problems[:5]:
        lines.append(f"- {problem}")
    if len(problems) > 5:
        lines.append(f"... та інші ({len(problems) - 5})")
    lines.append(
        "Перевірте GitHub Issue / parser-contract-drift.yml і за потреби оновіть знімок (--write)."
    )
    return "\n".join(lines)


def send_drift_telegram(bot_token: str, chat_id: str, problems: list[str]) -> bool:
    """POST a drift alert to the admin Telegram chat; False on any failure."""
    body = json.dumps({"chat_id": chat_id, "text": build_drift_alert_text(problems)}).encode(
        "utf-8"
    )
    request = urllib.request.Request(
        f"{TELEGRAM_BASE}{bot_token}/sendMessage",
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "publisher-svitlosk2-parser-contract",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - fixed API host
            result = json.loads(response.read().decode("utf-8"))
    except Exception:
        return False
    return isinstance(result, dict) and result.get("ok") is True


def main(
    argv: list[str] | None = None,
    *,
    fetch_schemas: Any = fetch_remote_schemas,
    fetch_manifest: Any = lambda: fetch_json(
        RAW_URL.format(repo=PARSER_REPO, ref=MANIFEST_BRANCH, path=MANIFEST_PATH)
    ),
    fetch_commit: Any = remote_commit,
    open_issue_fn: Any = ensure_drift_issue,
    send_telegram_fn: Any = send_drift_telegram,
    now: datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="refresh snapshot and lock")
    parser.add_argument("--check", action="store_true", help="compare snapshot with the parser")
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="compare the local snapshot with the lock (offline, used in CI)",
    )
    parser.add_argument(
        "--open-issue",
        action="store_true",
        help="open a deduplicated GitHub issue when drift is detected",
    )
    parser.add_argument(
        "--notify-telegram",
        action="store_true",
        help="send an admin Telegram alert when drift is detected",
    )
    args = parser.parse_args(argv)
    if not (args.write or args.check or args.local_only):
        args.check = True

    if args.write:
        try:
            commit = fetch_commit()
            remote_files = fetch_schemas()
            manifest = fetch_manifest()
        except Exception as exc:  # noqa: BLE001 - network failures must be explicit
            print(f"parser-contract: fetch failed ({exc.__class__.__name__})", file=sys.stderr)
            return 2
        write_snapshot(remote_files)
        new_lock = build_lock(
            commit=commit,
            fetched_at=now or datetime.now(UTC),
            remote_files=remote_files,
            manifest=manifest,
        )
        LOCK_PATH.write_text(
            yaml.safe_dump(new_lock, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
            newline="\n",
        )
        print(
            f"parser-contract: snapshot written from {PARSER_REPO}@"
            f"{commit[:12]} ({len(remote_files)} schemas)"
        )
        return 0

    try:
        lock = load_lock(LOCK_PATH)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"parser-contract: lock unreadable ({exc})", file=sys.stderr)
        return 2
    local_problems = compare_local(lock, CONTRACT_DIR)
    if local_problems:
        for problem in local_problems:
            print(f"  - {problem}")
        print(f"parser-contract: ПРОБЛЕМИ ({len(local_problems)}): snapshot != lock")
        return 1
    if args.local_only:
        print(f"parser-contract: snapshot == lock ({len(VENDORED)} schemas)")
        return 0

    try:
        remote_files = fetch_schemas()
        manifest = fetch_manifest()
        commit = fetch_commit()
    except Exception as exc:  # noqa: BLE001 - a failed check must be visible, not crash
        print(f"parser-contract: fetch failed ({exc.__class__.__name__})", file=sys.stderr)
        return 2
    problems = compare_remote(lock, remote_files) + manifest_problems(lock, manifest)
    locked_commit = str(lock.get("source", {}).get("commit", ""))
    if commit != locked_commit:
        print(
            f"parser-contract: парсер має новий коміт {commit[:12]} "
            f"(lock {locked_commit[:12]}); перевірка схем нижче"
        )
    if problems:
        for problem in problems:
            print(f"  - {problem}")
        print(f"parser-contract: DRIFT ({len(problems)}): контракт парсера змінився")
        issue_status = ""
        if args.open_issue:
            repo = os.environ.get("GITHUB_REPOSITORY", "")
            token = os.environ.get("GITHUB_TOKEN", "")
            if repo and token:
                issue_status = open_issue_fn(
                    repo,
                    token,
                    problems,
                    parser_commit=commit,
                    locked_commit=locked_commit,
                )
                print(f"parser-contract: issue {issue_status}")
            else:
                print("parser-contract: issue skipped (GITHUB_REPOSITORY/GITHUB_TOKEN missing)")
        if args.notify_telegram:
            if issue_status == "existing":
                print(
                    "parser-contract: telegram alert suppressed (open drift issue already exists)"
                )
            else:
                bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
                chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")
                if bot_token and chat_id:
                    sent = send_telegram_fn(bot_token, chat_id, problems)
                    print(f"parser-contract: telegram alert {'sent' if sent else 'failed'}")
                else:
                    print("parser-contract: telegram alert not configured (TELEGRAM_* env missing)")
        return 1
    print(
        f"parser-contract: drift не виявлено (commit {commit[:12]}, "
        f"manifest {manifest.get('schema_version')!r})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
