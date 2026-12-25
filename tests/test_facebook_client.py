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


class UnreadableResponse(FakeResponse):
    def json(self) -> dict[str, Any]:
        raise ValueError("not json")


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


def test_create_post_timeout_is_unknown_outcome() -> None:
    session = FakeSession([requests.ConnectionError("boom")])
    with pytest.raises(FacebookUnknownOutcome):
        _client(session).create_post("hello", [])
    assert len(session.calls) == 1  # never blindly resent


def test_upload_timeout_is_not_unknown_outcome() -> None:
    session = FakeSession([requests.ConnectionError("boom")])
    # No visible post exists yet: upload transport errors stay retryable.
    with pytest.raises(requests.ConnectionError):
        _client(session).upload_unpublished_photo(b"x")
    assert len(session.calls) == 1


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


# --------------------------------------------------------------------------- #
# p.3 — ambiguous create_post errors become unknown_outcome
# --------------------------------------------------------------------------- #
def test_create_post_http_500_json_error_is_unknown_outcome_without_retry() -> None:
    session = FakeSession([FakeResponse({"error": {"code": 1, "message": "internal error"}}, 500)])
    with pytest.raises(FacebookUnknownOutcome) as excinfo:
        _client(session).create_post("hello", [])

    assert len(session.calls) == 1
    cause = excinfo.value.__cause__
    assert isinstance(cause, FacebookApiError)
    assert cause.error_code == 1
    assert cause.http_status == 500
    assert cause.is_transient is True


@pytest.mark.parametrize(
    "error",
    [
        pytest.param({"code": 2, "message": "temporary"}, id="graph-code-2"),
        pytest.param({"code": 1, "message": "temporary"}, id="graph-code-1"),
        pytest.param(
            {"code": 100, "message": "temporary", "is_transient": True},
            id="is-transient-flag",
        ),
    ],
)
def test_create_post_transient_graph_signals_are_unknown_outcome(error: dict[str, Any]) -> None:
    session = FakeSession([FakeResponse({"error": error}, 400)])
    with pytest.raises(FacebookUnknownOutcome):
        _client(session).create_post("hello", [])
    assert len(session.calls) == 1  # ambiguous means never retried


@pytest.mark.parametrize(
    ("code", "status"),
    [
        pytest.param(100, 400, id="code-100"),
        pytest.param(190, 401, id="code-190"),
        pytest.param(200, 403, id="code-200"),
        pytest.param(10, 400, id="code-10"),
    ],
)
def test_create_post_definitive_graph_errors_raise_api_error(code: int, status: int) -> None:
    session = FakeSession([FakeResponse({"error": {"code": code, "message": "no"}}, status)])
    with pytest.raises(FacebookApiError) as excinfo:
        _client(session).create_post("hello", [])

    assert len(session.calls) == 1
    assert excinfo.value.error_code == code
    assert excinfo.value.http_status == status
    assert excinfo.value.is_transient is False


@pytest.mark.parametrize("code", [4, 17, 32, 613])
def test_create_post_rate_limit_retries_then_succeeds(code: int) -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse({"error": {"code": code, "message": "rate limit"}}, 429),
            FakeResponse({"id": "111_222"}),
        ]
    )
    post_id = _client(session, sleeps).create_post("hello", [])
    assert post_id == "111_222"
    assert len(session.calls) == 2
    assert sleeps == [1.0]


def test_create_post_rate_limit_exhausted_is_definitive_api_error() -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse({"error": {"code": 4, "message": "rate limit"}}, 429),
            FakeResponse({"error": {"code": 4, "message": "rate limit"}}, 429),
            FakeResponse({"error": {"code": 4, "message": "rate limit"}}, 429),
        ]
    )
    with pytest.raises(FacebookApiError) as excinfo:
        _client(session, sleeps).create_post("hello", [])

    assert excinfo.value.error_code == 4
    assert excinfo.value.http_status == 429
    assert excinfo.value.is_transient is False
    assert len(session.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_create_post_unreadable_response_is_unknown_outcome() -> None:
    session = FakeSession([UnreadableResponse({}, 502)])
    with pytest.raises(FacebookUnknownOutcome):
        _client(session).create_post("hello", [])
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="empty-object"),
        pytest.param({"id": ""}, id="empty-id"),
        pytest.param({"id": "   "}, id="blank-id"),
        pytest.param({"id": 123}, id="non-string-id"),
    ],
)
def test_create_post_missing_or_invalid_id_is_unknown_outcome(body: dict[str, Any]) -> None:
    session = FakeSession([FakeResponse(body)])
    with pytest.raises(FacebookUnknownOutcome):
        _client(session).create_post("hello", [])
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    ("status", "body", "expected_transient"),
    [
        pytest.param(503, {"code": 1, "message": "down"}, True, id="http-5xx"),
        pytest.param(400, {"code": 2, "message": "temporary"}, False, id="code-2-only"),
        pytest.param(
            400,
            {"code": 100, "message": "temporary", "is_transient": True},
            True,
            id="graph-is-transient",
        ),
        pytest.param(400, {"code": 100, "message": "no"}, False, id="definitive"),
    ],
)
def test_upload_errors_record_http_status_and_transient_without_becoming_unknown(
    status: int, body: dict[str, Any], expected_transient: bool
) -> None:
    session = FakeSession([FakeResponse({"error": body}, status)])
    with pytest.raises(FacebookApiError) as excinfo:
        _client(session).upload_unpublished_photo(b"png-bytes")

    assert len(session.calls) == 1
    assert excinfo.value.http_status == status
    assert excinfo.value.is_transient is expected_transient
    assert excinfo.value.error_code == body["code"]


def test_upload_http_500_and_missing_id_are_not_unknown_outcome() -> None:
    session = FakeSession([FakeResponse({"error": {"code": 1, "message": "down"}}, 500)])
    with pytest.raises(FacebookApiError):
        _client(session).upload_unpublished_photo(b"png-bytes")

    missing_id = FakeSession([FakeResponse({"id": ""})])
    with pytest.raises(FacebookApiError):
        _client(missing_id).upload_unpublished_photo(b"png-bytes")
