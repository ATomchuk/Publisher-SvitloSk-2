"""Canonical JSON serialization and SHA-256 of datasets (TZ section 2.4)."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_bytes(value: Any) -> bytes:
    """Serialize a parsed JSON value canonically: sorted keys, compact
    separators, no ASCII escaping, UTF-8 without a trailing newline."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def sha256_of_dataset(value: Any) -> str:
    """Return the lowercase hex SHA-256 of the canonical dataset bytes."""
    return hashlib.sha256(canonical_bytes(value)).hexdigest()
