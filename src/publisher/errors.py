"""Typed errors for publisher core (fail-closed: callers freeze, never guess)."""

from __future__ import annotations


class PublisherError(Exception):
    """Base class for expected, reportable publisher failures."""


class SourceUnavailable(PublisherError):
    """A required source document could not be fetched or parsed."""


class SchemaInvalid(PublisherError):
    """A document does not satisfy its JSON schema."""


class StateCorrupt(PublisherError):
    """Stored state is unreadable or fails schema validation."""
