"""Facebook Graph API client tests (fake session, no network).

Traceability: REQ-FB-002, REQ-FB-005
"""

import json
from typing import Any

import pytest
import requests

from publisher.facebook_client import (
    FacebookApiError,
    FacebookUnknownOutcome,
    RealFacebookClient,
)


class FakeResponse:
    def __init__(self, body: dict[str, Any], status_code: int = 200) -> None:
        self._body = body
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._body


class FakeSession:
    def __init__(self, results: list) -> None:
        self.results = list(results)
        self.calls: list[dict[str, Any]] = []

    def _next(self, method: str, url: str, kwargs: dict[str, Any]):
        self.calls.append({"method": method, "url": url, **kwargs})
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._next("POST", url, kwargs)

    def delete(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._next("DELETE", url, kwargs)


def _client(session: FakeSession, sleeps: list[float] | None = None) -> RealFacebookClient:
    return RealFacebookClient(
        "111",
        "tok",
        session=session,  # type: ignore[arg-type]
        min_interval_s=0,
        sleeper=(sleeps.append if sleeps is not None else lambda s: None),
    )


def test_upload_unpublished_photo_payload() -> None:
    session = FakeSession([FakeResponse({"id": "photo-1"})])
    photo_id = _client(session).upload_unpublished_photo(b"png-bytes")
    assert photo_id == "photo-1"
    call = session.calls[0]
    assert call["url"].endswith("/v19.0/111/photos")
    assert call["data"]["published"] == "false"
    assert call["files"]["source"][1] == b"png-bytes"


def test_create_post_attached_media_order() -> None:
    session = FakeSession([FakeResponse({"id": "111_222"})])
    post_id = _client(session).create_post("hello", ["p1", "p2", "p3", "p4"])
    assert post_id == "111_222"
    call = session.calls[0]
    assert call["url"].endswith("/v19.0/111/feed")
    attached = json.loads(call["data"]["attached_media"])
    assert [a["media_fbid"] for a in attached] == ["p1", "p2", "p3", "p4"]


def test_create_text_only_post_omits_attached_media() -> None:
    session = FakeSession([FakeResponse({"id": "111_223"})])
    post_id = _client(session).create_post("continued text", [])
    assert post_id == "111_223"
    call = session.calls[0]
    assert call["data"]["message"] == "continued text"
    assert "attached_media" not in call["data"]


def test_creation_timeout_is_unknown_outcome() -> None:
    session = FakeSession([requests.ConnectionError("boom")])
    with pytest.raises(FacebookUnknownOutcome):
        _client(session).upload_unpublished_photo(b"x")
    assert len(session.calls) == 1  # never blindly resent


def test_upload_unpublished_photo_retries_rate_limit() -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse({"error": {"code": 4, "message": "rate limit"}}, 400),
            FakeResponse({"id": "photo-2"}),
        ]
    )
    photo_id = _client(session, sleeps).upload_unpublished_photo(b"png-bytes")
    assert photo_id == "photo-2"
    assert len(session.calls) == 2
    assert sleeps == [1.0]


def test_edit_retries_after_rate_limit() -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse({"error": {"code": 4, "message": "rate limit"}}, 400),
            FakeResponse({"success": True}),
        ]
    )
    _client(session, sleeps).edit_post("111_222", "new text")
    assert len(session.calls) == 2
    assert sleeps == [1.0]


def test_edit_definitive_error_raises() -> None:
    session = FakeSession([FakeResponse({"error": {"code": 100, "message": "nope"}}, 400)])
    with pytest.raises(FacebookApiError):
        _client(session).edit_post("111_222", "x")


def test_delete_not_found_is_success() -> None:
    session = FakeSession([FakeResponse({"error": {"code": 100, "message": "gone"}}, 400)])
    _client(session).delete_post("111_222")  # must not raise
    assert session.calls[0]["method"] == "DELETE"
