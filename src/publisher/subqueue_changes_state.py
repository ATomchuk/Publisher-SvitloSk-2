"""Publication journal for subqueue mass-change posts (``subqueue-changes-state.json``).

Traceability: REQ-OPS-011.

Deduplication is keyed by canonical mass-change group keys
(``reference_version|settlement_id|old>new``) persisted inside each batch
record's ``item_keys`` — never by the rolling ``changes.json`` SHA-256.
Fail-closed semantics mirror :mod:`publisher.digest_state`.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from publisher.errors import StateCorrupt
from publisher.validation import SchemaValidator

SUBQUEUE_CHANGES_STATE_FILENAME = "subqueue-changes-state.json"
SUBQUEUE_CHANGES_STATE_SCHEMA = "SUBQUEUE_CHANGES_STATE_v1.schema.json"
SUBQUEUE_CHANGES_STATE_SCHEMA_VERSION = 1

_BATCH_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}:[0-9a-f]{12}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def empty_subqueue_changes_state() -> dict[str, Any]:
    """Return a fresh, schema-valid empty journal."""
    return {
        "schema_version": SUBQUEUE_CHANGES_STATE_SCHEMA_VERSION,
        "last_reference_version": None,
        "publications": [],
        "alerts_sent": [],
    }


def _duplicate_batch_errors(state: Mapping[str, Any]) -> list[str]:
    publications = state.get("publications")
    if not isinstance(publications, list):
        return []
    seen: set[Any] = set()
    for index, record in enumerate(publications):
        if not isinstance(record, Mapping):
            continue
        batch_id = record.get("batch_id")
        if batch_id in seen:
            return [f"publications[{index}]: duplicate batch_id {batch_id!r}"]
        seen.add(batch_id)
    return []


def _validation_errors(state: Any) -> list[str]:
    if not isinstance(state, Mapping):
        return ["subqueue changes state is not a JSON object"]
    payload = dict(state)
    errors = SchemaValidator().validate_own(SUBQUEUE_CHANGES_STATE_SCHEMA, payload)
    if errors:
        return errors
    return _duplicate_batch_errors(payload)


def load_subqueue_changes_state(path: Path) -> dict[str, Any]:
    """Load and validate the subqueue mass-changes journal.

    A missing file returns :func:`empty_subqueue_changes_state`.  Any
    unreadable, non-JSON, non-object, schema-invalid or duplicate-batch journal
    raises :class:`publisher.errors.StateCorrupt`.
    """
    target = Path(path)
    if not target.exists():
        return empty_subqueue_changes_state()
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise StateCorrupt(f"subqueue changes state unreadable: {exc}") from exc
    try:
        loaded: Any = json.loads(text)
    except ValueError as exc:
        raise StateCorrupt(f"subqueue changes state is not valid JSON: {exc}") from exc
    if not isinstance(loaded, dict):
        raise StateCorrupt("subqueue changes state is not a JSON object")
    errors = _validation_errors(loaded)
    if errors:
        raise StateCorrupt(f"subqueue changes state schema: {errors[0]}")
    return loaded


def write_subqueue_changes_state(path: Path, state: Mapping[str, Any]) -> None:
    """Validate ``state`` and atomically replace ``path`` (UTF-8, LF)."""
    errors = _validation_errors(state)
    if errors:
        raise StateCorrupt(f"subqueue changes state schema: {errors[0]}")
    payload = dict(state)
    target = Path(path)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=".subqueue-changes-state-", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def known_item_keys(state: Mapping[str, Any]) -> set[str]:
    """Return every canonical mass-change key already recorded in the journal."""
    keys: set[str] = set()
    publications = state.get("publications")
    if not isinstance(publications, list):
        return keys
    for record in publications:
        if not isinstance(record, Mapping):
            continue
        item_keys = record.get("item_keys")
        if isinstance(item_keys, list):
            for key in item_keys:
                if isinstance(key, str) and key:
                    keys.add(key)
    return keys


def find_batch(state: Mapping[str, Any], batch_id: str) -> dict[str, Any] | None:
    """Return the live publication record for ``batch_id`` or ``None``."""
    publications = state.get("publications")
    if not isinstance(publications, list):
        return None
    for record in publications:
        if isinstance(record, dict) and record.get("batch_id") == batch_id:
            return record
    return None


def create_batch_record(
    state: dict[str, Any],
    *,
    batch_id: str,
    reference_version: str,
    item_keys: Sequence[str],
    source_sha256: str,
    telegram_text: str,
    facebook_text: str,
) -> dict[str, Any]:
    """Create and append a new ``partial`` batch record (idempotent if existing)."""
    if _BATCH_ID_RE.fullmatch(batch_id) is None:
        raise ValueError(f"invalid batch_id: {batch_id!r}")
    date.fromisoformat(reference_version)
    if not item_keys or any(not isinstance(k, str) or not k for k in item_keys):
        raise ValueError("item_keys must be a non-empty sequence of non-empty strings")
    if _SHA256_RE.fullmatch(source_sha256) is None:
        raise ValueError("source_sha256 must be 64 lowercase hex characters")
    if not telegram_text or not facebook_text:
        raise ValueError("telegram_text and facebook_text must be non-empty")

    existing = find_batch(state, batch_id)
    if existing is not None:
        return existing

    publications = state.get("publications")
    if publications is None:
        publications = []
        state["publications"] = publications
    if not isinstance(publications, list):
        raise StateCorrupt("subqueue changes state publications is not an array")

    unique_keys = sorted(set(item_keys))
    record: dict[str, Any] = {
        "batch_id": batch_id,
        "reference_version": reference_version,
        "item_keys": unique_keys,
        "source_sha256": source_sha256,
        "status": "partial",
        "messages": {
            "telegram": telegram_text,
            "facebook": facebook_text,
        },
        "telegram": None,
        "facebook": None,
        "first_published_at": None,
    }
    publications.append(record)
    return record


def alert_key_sent(state: Mapping[str, Any], key: str) -> bool:
    """True when the admin-alert dedup ``key`` was already recorded."""
    alerts = state.get("alerts_sent")
    return isinstance(alerts, list) and key in alerts


def add_alert_key(state: dict[str, Any], key: str) -> None:
    """Record an admin-alert dedup key once (idempotent)."""
    if not isinstance(key, str) or not key:
        raise ValueError("alert key must be a non-empty string")
    alerts = state.get("alerts_sent")
    if alerts is None:
        state["alerts_sent"] = [key]
        return
    if not isinstance(alerts, list):
        raise StateCorrupt("subqueue changes state alerts_sent is not an array")
    if key not in alerts:
        alerts.append(key)
