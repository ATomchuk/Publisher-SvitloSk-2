"""Product message catalog (ADR-0007).

Every user-visible product string is rendered from ``messages/<lang>.yml``;
code keeps no Cyrillic UI literals outside the catalog. The language is chosen
once per process from ``PUBLISHER_LANG`` (default ``uk``); a translation is
added by dropping ``messages/<lang>.yml`` with the same keys and placeholders.

Missing keys, unknown languages, malformed catalogs and unfilled placeholders
raise :class:`MessageError` — fail-closed, never a silent half-translated post.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

MESSAGES_DIR = Path(__file__).resolve().parents[2] / "messages"
DEFAULT_LANGUAGE = "uk"
SUPPORTED_SCHEMA_VERSION = 1
_cache: dict[str, dict[str, Any]] = {}


class MessageError(RuntimeError):
    """The message catalog is missing a language, a key or a placeholder."""


def available_languages(messages_dir: Path | None = None) -> tuple[str, ...]:
    """Languages with a catalog file, sorted."""
    directory = messages_dir or MESSAGES_DIR
    return tuple(sorted(path.stem for path in directory.glob("*.yml")))


def current_language() -> str:
    """Language for this process (``PUBLISHER_LANG``, default ``uk``)."""
    return os.environ.get("PUBLISHER_LANG") or DEFAULT_LANGUAGE


def _flatten(value: Any, prefix: str, out: dict[str, Any]) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            _flatten(nested, f"{prefix}.{key}" if prefix else str(key), out)
        return
    if prefix:
        out[prefix] = value


def load_catalog(lang: str | None = None, messages_dir: Path | None = None) -> dict[str, Any]:
    """Load and flatten one catalog; cached per language."""
    language = lang or current_language()
    directory = messages_dir or MESSAGES_DIR
    cache_key = f"{directory}::{language}"
    if cache_key in _cache:
        return _cache[cache_key]
    path = directory / f"{language}.yml"
    if not path.exists():
        raise MessageError(
            f"catalog {language!r} is missing ({path}); available: "
            f"{', '.join(available_languages(directory)) or 'none'}"
        )
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise MessageError(f"catalog {language!r} is not valid YAML: {exc}") from None
    if not isinstance(loaded, dict):
        raise MessageError(f"catalog {language!r} is not a mapping")
    if loaded.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        raise MessageError(
            f"catalog {language!r}: unsupported schema_version "
            f"{loaded.get('schema_version')!r} (expected {SUPPORTED_SCHEMA_VERSION})"
        )
    if loaded.get("lang") != language:
        raise MessageError(f"catalog {language!r}: declares lang {loaded.get('lang')!r}")
    flat: dict[str, Any] = {}
    _flatten(
        {key: value for key, value in loaded.items() if key not in {"schema_version", "lang"}},
        "",
        flat,
    )
    _cache[cache_key] = flat
    return flat


def msg(key: str, *, lang: str | None = None, **params: Any) -> str:
    """Return one catalog string with ``{placeholders}`` filled."""
    catalog = load_catalog(lang)
    if key not in catalog:
        raise MessageError(f"message key {key!r} is missing in catalog {current_language()!r}")
    template = catalog[key]
    if not isinstance(template, str):
        raise MessageError(f"message key {key!r} is not a string")
    try:
        return template.format(**params)
    except (KeyError, IndexError) as exc:
        raise MessageError(f"message key {key!r}: unfilled placeholder {exc}") from None


def msg_list(
    key: str, *, lang: str | None = None, messages_dir: Path | None = None
) -> tuple[str, ...]:
    """Return one catalog list (for fallbacks such as month names)."""
    catalog = load_catalog(lang, messages_dir)
    if key not in catalog:
        raise MessageError(f"message key {key!r} is missing in catalog {current_language()!r}")
    value = catalog[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise MessageError(f"message key {key!r} is not a list of strings")
    return tuple(value)


def reset_cache() -> None:
    """Drop the catalog cache (tests switch ``PUBLISHER_LANG``)."""
    _cache.clear()
