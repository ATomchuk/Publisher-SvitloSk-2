"""Publication journal for statistical digests (``digest-state.json``).

The journal is the idempotency record for the weekly/monthly digests: one
publication per ``kind`` + ``period`` with the source revision/SHA that was
published, per-channel remote ids and post-publication change history.  It
lives on the ``state`` branch and is deliberately independent from the daily
``state.json`` and from the 35-day retention.

Fail-closed rules:

* a missing file means a fresh :func:`empty_digest_state`;
* unreadable, non-JSON, schema-invalid or ambiguous (duplicate kind+period)
  content raises :class:`publisher.errors.StateCorrupt` — callers must not
  publish on top of a corrupt journal;
* :func:`write_digest_state` validates before writing and replaces the file
  atomically (temp file in the same directory + ``os.replace``), UTF-8, LF
  endings, so a crash never leaves a half-written journal;
* a publication record is never silently rewritten.  :func:`ensure_publication`
  creates the record for a new ``kind``/``period`` and, when the record already
  exists with the same revision and SHA, returns it unchanged.  If the existing
  record carries a different revision or SHA it is returned **unchanged** as
  well: the caller decides whether that is a post-publication source change
  (``post_publish_changes`` + one alert, published post untouched), an explicit
  ``--replace`` (new post, old ids preserved in ``previous_remote_ids``) or a
  hard error.  This module never overwrites, increments or clears such a
  record.

The JSON shape is described by ``schemas/DIGEST_STATE_v1.schema.json``
(Draft 2020-12).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from publisher.errors import StateCorrupt
from publisher.validation import SchemaValidator

DIGEST_STATE_FILENAME = "digest-state.json"
DIGEST_STATE_SCHEMA = "DIGEST_STATE_v1.schema.json"
DIGEST_STATE_SCHEMA_VERSION = 1

STATS_DIGEST_KINDS: tuple[str, ...] = ("weekly", "monthly")

_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def empty_digest_state() -> dict[str, Any]:
    """Return a fresh, schema-valid empty journal."""
    return {
        "schema_version": DIGEST_STATE_SCHEMA_VERSION,
        "last_weekly": None,
        "last_monthly": None,
        "publications": [],
        "alerts_sent": [],
    }


def _duplicate_publication_errors(state: Mapping[str, Any]) -> list[str]:
    """Return the first duplicate ``kind`` + ``period`` problem, if any."""
    publications = state.get("publications")
    if not isinstance(publications, list):
        return []
    seen: set[tuple[Any, Any]] = set()
    for index, publication in enumerate(publications):
        if not isinstance(publication, Mapping):
            continue
        key = (publication.get("kind"), publication.get("period"))
        if key in seen:
            return [f"publications[{index}]: duplicate record for {key[0]} {key[1]}"]
        seen.add(key)
    return []


def _validation_errors(state: Any) -> list[str]:
    if not isinstance(state, Mapping):
        return ["digest state is not a JSON object"]
    payload = dict(state)
    errors = SchemaValidator().validate_own(DIGEST_STATE_SCHEMA, payload)
    if errors:
        return errors
    return _duplicate_publication_errors(payload)


def load_digest_state(path: Path) -> dict[str, Any]:
    """Load and validate the digest journal.

    A missing file yields :func:`empty_digest_state`.  Unreadable, non-JSON,
    non-object, schema-invalid or duplicate-key content raises
    :class:`publisher.errors.StateCorrupt`.
    """
    target = Path(path)
    if not target.exists():
        return empty_digest_state()
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise StateCorrupt(f"digest state unreadable: {exc}") from exc
    try:
        loaded: Any = json.loads(text)
    except ValueError as exc:
        raise StateCorrupt(f"digest state is not valid JSON: {exc}") from exc
    if not isinstance(loaded, dict):
        raise StateCorrupt("digest state is not a JSON object")
    errors = _validation_errors(loaded)
    if errors:
        raise StateCorrupt(f"digest state schema: {errors[0]}")
    return loaded


def write_digest_state(path: Path, state: Mapping[str, Any]) -> None:
    """Validate ``state`` and replace ``path`` atomically (UTF-8, LF).

    Raises :class:`publisher.errors.StateCorrupt` without touching the file
    when the state does not satisfy the schema or contains duplicate
    ``kind`` + ``period`` records.  Parent directories are created as needed.
    """
    errors = _validation_errors(state)
    if errors:
        raise StateCorrupt(f"digest state schema: {errors[0]}")
    payload = dict(state)
    target = Path(path)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".digest-state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def find_publication(state: Mapping[str, Any], kind: str, period: str) -> dict[str, Any] | None:
    """Return the live publication record for ``kind``/``period`` or ``None``.

    The returned dict is the object inside ``state["publications"]``; callers
    mutate it in place and persist the whole state with :func:`write_digest_state`.
    """
    publications = state.get("publications")
    if not isinstance(publications, list):
        return None
    for publication in publications:
        if (
            isinstance(publication, dict)
            and publication.get("kind") == kind
            and publication.get("period") == period
        ):
            return publication
    return None


def _validate_new_publication_args(
    *,
    kind: str,
    period: str,
    revision: int,
    source_sha256: str,
    now_iso: str,
) -> None:
    """Reject a malformed identity before it can enter the journal."""
    if kind == "weekly":
        match = _WEEK_RE.fullmatch(period)
        if match is None:
            raise ValueError(f"invalid ISO week id: {period!r}")
        try:
            date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
        except ValueError as exc:
            raise ValueError(f"invalid ISO week id: {period!r}") from exc
    elif kind == "monthly":
        if _MONTH_RE.fullmatch(period) is None:
            raise ValueError(f"invalid calendar month id: {period!r}")
    else:
        raise ValueError(f"unsupported stats digest kind: {kind!r}")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise ValueError(f"revision must be a positive integer, got {revision!r}")
    if not isinstance(source_sha256, str) or _SHA256_RE.fullmatch(source_sha256) is None:
        raise ValueError("source_sha256 must be 64 lowercase hex characters")
    if not isinstance(now_iso, str) or not now_iso:
        raise ValueError("now_iso must be a non-empty ISO date-time string")
    try:
        datetime.fromisoformat(now_iso)
    except ValueError as exc:
        raise ValueError(f"now_iso is not an ISO date-time: {now_iso!r}") from exc


def ensure_publication(
    state: dict[str, Any],
    *,
    kind: str,
    period: str,
    revision: int,
    source_sha256: str,
    now_iso: str,
) -> dict[str, Any]:
    """Return the publication record for ``kind``/``period``, creating it if absent.

    A new record is created with ``status="partial"``, ``telegram=None``,
    ``facebook=None``, ``first_published_at=None`` and empty
    ``post_publish_changes``/``previous_remote_ids``: nothing is considered
    published until the caller records a channel success.  The returned dict is
    the live record inside ``state["publications"]``.

    An existing record is returned unchanged.  In particular, when its
    ``revision`` or ``source_sha256`` differs from the arguments, this function
    does **not** overwrite, reset or append anything: the caller must compare
    ``record["revision"]`` / ``record["source_sha256"]`` and decide between a
    post-publication change record, an explicit ``--replace`` or a failure.
    ``last_weekly``/``last_monthly`` are likewise left to the caller and are
    updated only after a successful publication.

    ``now_iso`` is validated for a consistent pipeline clock but is not stored
    on a brand-new record (the schema has no ``created_at`` field; the first
    publication timestamp is ``first_published_at``, set by the caller after the
    first successful channel).  Malformed ``kind``/``period``/``revision``/
    ``source_sha256``/``now_iso`` arguments raise :class:`ValueError`.
    """
    _validate_new_publication_args(
        kind=kind,
        period=period,
        revision=revision,
        source_sha256=source_sha256,
        now_iso=now_iso,
    )
    existing = find_publication(state, kind, period)
    if existing is not None:
        return existing
    publications = state.get("publications")
    if publications is None:
        publications = []
        state["publications"] = publications
    if not isinstance(publications, list):
        raise StateCorrupt("digest state publications is not an array")
    record: dict[str, Any] = {
        "kind": kind,
        "period": period,
        "revision": revision,
        "source_sha256": source_sha256,
        "status": "partial",
        "telegram": None,
        "facebook": None,
        "first_published_at": None,
        "post_publish_changes": [],
        "previous_remote_ids": [],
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
        raise StateCorrupt("digest state alerts_sent is not an array")
    if key not in alerts:
        alerts.append(key)
