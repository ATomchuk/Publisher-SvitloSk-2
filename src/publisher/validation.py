"""JSON-schema validation for parser inputs and publisher own outputs.

Parser schemas are vendored snapshots in ``schemas/parser/`` (see its README);
publisher own schemas live in ``schemas/`` next to the packaged copies.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

REPO_ROOT = Path(__file__).resolve().parents[2]


class SchemaValidator:
    """Validates instances against parser and publisher JSON schemas."""

    def __init__(
        self,
        parser_schema_dir: Path | None = None,
        own_schema_dir: Path | None = None,
    ) -> None:
        self._parser_dir = parser_schema_dir or REPO_ROOT / "schemas" / "parser"
        self._own_dir = own_schema_dir or REPO_ROOT / "schemas"
        self._cache: dict[Path, dict[str, Any]] = {}
        self._checker = FormatChecker()

    def _load(self, path: Path) -> dict[str, Any]:
        cached = self._cache.get(path)
        if cached is None:
            loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            self._cache[path] = loaded
            cached = loaded
        return cached

    def _validate(self, schema: dict[str, Any], instance: Any) -> list[str]:
        validator = Draft202012Validator(schema, format_checker=self._checker)
        errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
        messages: list[str] = []
        for error in errors:
            location = "/".join(str(part) for part in error.absolute_path)
            messages.append(f"{location}: {error.message}" if location else error.message)
        return messages

    def validate_parser(self, schema_name: str, instance: Any) -> list[str]:
        """Validate against a vendored parser schema file name."""
        return self._validate(self._load(self._parser_dir / schema_name), instance)

    def validate_own(self, schema_name: str, instance: Any) -> list[str]:
        """Validate against a publisher schema file name from ``schemas/``."""
        return self._validate(self._load(self._own_dir / schema_name), instance)
