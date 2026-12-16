"""Publication state (TZ sections 6.2, 10.2): file backend behind an interface.

The production backend stores ``state.json`` on the ``state`` branch of this
repository; the file backend below serves local runs and tests through the
same interface, so the backend can be swapped without touching run logic.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol

from publisher.errors import StateCorrupt
from publisher.validation import SchemaValidator

StateData = dict[str, Any]
STATE_SCHEMA = "STATE_v2.schema.json"
STATE_SCHEMA_VERSION = 2


def empty_state() -> StateData:
    """Return a fresh, schema-valid empty state."""
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "cover_published_date": None,
        "last_rotation_date": None,
        "last_successful_runs": {},
        "day_log": [],
        "day_log_started_at": None,
        "materials": [],
    }


def migrate_state(loaded: dict[str, Any]) -> dict[str, Any]:
    """Upgrade an older state document in memory (ADR-0003 schema v2)."""
    version = loaded.get("schema_version")
    if version == 1:
        loaded = dict(loaded)
        loaded["schema_version"] = STATE_SCHEMA_VERSION
        loaded.setdefault("day_log", [])
    return loaded


class StateStore(Protocol):
    """Reads and atomically writes the publisher state document."""

    def read(self) -> StateData:
        """Return current state, or an empty state when none exists yet."""
        ...

    def write(self, state: StateData) -> None:
        """Persist ``state`` atomically after schema validation."""
        ...


class FileStateStore:
    """Stores state as one JSON file; missing file means empty state."""

    def __init__(self, path: Path, validator: SchemaValidator | None = None) -> None:
        self._path = path
        self._validator = validator or SchemaValidator()

    @property
    def path(self) -> Path:
        return self._path

    def read(self) -> StateData:
        """Load and schema-validate state; corrupt content raises."""
        if not self._path.exists():
            return empty_state()
        try:
            loaded: Any = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StateCorrupt(f"state unreadable: {exc}") from exc
        if not isinstance(loaded, dict):
            raise StateCorrupt("state is not a JSON object")
        migrated = migrate_state(loaded)
        errors = self._validator.validate_own(STATE_SCHEMA, migrated)
        if errors:
            raise StateCorrupt(f"state schema: {errors[0]}")
        return migrated

    def write(self, state: StateData) -> None:
        """Validate, then replace the state file atomically."""
        errors = self._validator.validate_own(STATE_SCHEMA, state)
        if errors:
            raise StateCorrupt(f"state schema: {errors[0]}")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(dir=self._path.parent, prefix=".state-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.replace(tmp_name, self._path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise


def touch_successful_runs(state: StateData, when_iso: str, dataset_keys: Iterable[str]) -> None:
    """Record the run time for each successfully verified source dataset."""
    runs = state.setdefault("last_successful_runs", {})
    if not isinstance(runs, dict):
        raise StateCorrupt("state last_successful_runs is not an object")
    for key in dataset_keys:
        runs[f"source:{key}"] = when_iso
