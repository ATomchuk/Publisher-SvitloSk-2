"""Facebook Graph API client (TZ section 4.3).

Creation calls are never blindly retried. Only explicit Graph rate-limit
errors (codes ``4, 17, 32, 613``) are retried up to 3 times. For
``create_post`` an ambiguous failure (HTTP 5xx, ``error.is_transient``, Graph
codes 1/2, transport loss, unreadable response or a response without an id)
raises :class:`FacebookUnknownOutcome`, so the planner records
``unknown_outcome`` instead of risking a duplicate post. ``upload_unpublished_photo``
never becomes an unknown *post* outcome: no visible post exists yet, so any
upload error stays retryable. Idempotent calls (edit, delete) retry up to 3
times with 1/2/4 s backoff. A Graph ``code 100`` (object does not exist) on
delete counts as success — the desired end state is already reached.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, Protocol

import requests

from publisher.errors import PublisherError

API_BASE = "https://graph.facebook.com/"
DEFAULT_API_VERSION = "v19.0"
RATE_LIMIT_CODES = frozenset({4, 17, 32, 613})
TRANSIENT_ERROR_CODES = frozenset({1, 2})


class FacebookApiError(PublisherError):
    """Definitive Graph API error (the API answered no)."""

    def __init__(
        self,
        error_code: int | None,
        message: str,
        http_status: int | None = None,
        is_transient: bool = False,
    ) -> None:
        super().__init__(f"facebook graph {error_code}: {message}")
        self.error_code = error_code
        self.description = message
        self.http_status = http_status
        self.is_transient = is_transient


class FacebookUnknownOutcome(PublisherError):
    """Creation outcome unknown (timeout/transport loss); do not resend."""


class FacebookClient(Protocol):
    """Minimal page surface used by the Facebook planner."""

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        """Upload one unpublished photo; return its photo id."""
        ...

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        """Create a feed post with attached media in order; return post id."""
        ...

    def edit_post(self, post_id: str, message: str) -> None:
        """Edit the message text of an existing post."""
        ...

    def delete_post(self, post_id: str) -> None:
        """Delete a post (idempotent helper)."""
        ...


class RealFacebookClient:
    """Graph API client for one page, with 1 s pacing between calls."""

    def __init__(
        self,
        page_id: str,
        access_token: str,
        api_version: str = DEFAULT_API_VERSION,
        session: requests.Session | None = None,
        min_interval_s: float = 1.0,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base = f"{API_BASE}{api_version.strip('/')}/"
        self._page_id = page_id
        self._token = access_token
        self._session = session or requests.Session()
        self._min_interval = min_interval_s
        self._sleep = sleeper
        self._clock = clock
        self._last_call_at: float | None = None

    def _pace(self) -> None:
        now = self._clock()
        if self._last_call_at is not None and self._min_interval > 0:
            wait = self._min_interval - (now - self._last_call_at)
            if wait > 0:
                self._sleep(wait)
        self._last_call_at = self._clock()

    def _parse(self, response: Any, *, creation: bool) -> dict[str, Any]:
        status_code = getattr(response, "status_code", None)
        http_status = status_code if isinstance(status_code, int) else None
        http_transient = http_status is not None and http_status >= 500
        try:
            body = response.json()
        except ValueError as exc:
            if creation:
                raise FacebookUnknownOutcome("create outcome unknown: unreadable response") from exc
            raise FacebookApiError(
                None,
                "unreadable response",
                http_status=http_status,
                is_transient=http_transient,
            ) from exc
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            error = body["error"]
            raw_code = error.get("code")
            code = (
                raw_code if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
            )
            message = str(error.get("message", ""))[:200]
            raw_is_transient = error.get("is_transient")
            is_transient = http_transient or raw_is_transient is True
            raise FacebookApiError(
                code,
                message,
                http_status=http_status,
                is_transient=is_transient,
            )
        if isinstance(body, dict):
            return body
        if creation:
            raise FacebookUnknownOutcome("create outcome unknown: unexpected response")
        raise FacebookApiError(
            None,
            "unexpected response",
            http_status=http_status,
            is_transient=http_transient,
        )

    def _call_once(
        self,
        path: str,
        *,
        creation: bool,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        method: str = "POST",
    ) -> dict[str, Any]:
        self._pace()
        payload = {"access_token": self._token, **(data or {})}
        try:
            if method == "DELETE":
                response = self._session.delete(self._base + path, params=payload, timeout=30)
            else:
                response = self._session.post(
                    self._base + path, data=payload, files=files, timeout=30
                )
        except requests.RequestException as exc:
            if creation:
                raise FacebookUnknownOutcome(
                    f"create outcome unknown: {exc.__class__.__name__}"
                ) from exc
            raise
        return self._parse(response, creation=creation)

    def _call_idempotent(
        self,
        path: str,
        *,
        data: dict[str, Any] | None = None,
        method: str = "POST",
        not_found_ok: bool = False,
    ) -> dict[str, Any]:
        delays = (1.0, 2.0, 4.0)
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                return self._call_once(path, creation=False, data=data, method=method)
            except FacebookApiError as exc:
                if not_found_ok and exc.error_code == 100:
                    return {}
                last_error = exc
                if exc.error_code in RATE_LIMIT_CODES and attempt < 2:
                    self._sleep(delays[attempt])
                    continue
                raise
            except requests.RequestException as exc:
                last_error = exc
                if attempt < 2:
                    self._sleep(delays[attempt])
        assert last_error is not None
        if isinstance(last_error, requests.RequestException):
            raise FacebookApiError(
                None, f"transport failure after retries: {last_error.__class__.__name__}"
            ) from last_error
        raise last_error

    def _call_creation_with_rate_limit(
        self,
        path: str,
        *,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        attempts: int = 3,
        creation: bool = True,
    ) -> dict[str, Any]:
        """Execute a creation call, retrying only definitive Graph rate limits.

        ``creation=True`` keeps the conservative post-creation semantics:
        transport loss and unreadable responses raise
        :class:`FacebookUnknownOutcome` immediately. ``creation=False`` (used by
        unpublished photo upload) never translates such failures into an unknown
        visible post; the caller decides whether to retry.
        """
        delays = (1.0, 2.0)
        for attempt in range(attempts):
            try:
                return self._call_once(path, creation=creation, data=data, files=files)
            except FacebookApiError as exc:
                if exc.error_code in RATE_LIMIT_CODES and attempt + 1 < attempts:
                    self._sleep(delays[attempt] if attempt < len(delays) else delays[-1])
                    continue
                raise
        raise FacebookApiError(None, "creation retries exhausted")

    def upload_unpublished_photo(self, image_bytes: bytes) -> str:
        result = self._call_creation_with_rate_limit(
            f"{self._page_id}/photos",
            data={"published": "false"},
            files={"source": ("image.png", image_bytes, "image/png")},
            creation=False,
        )
        photo_id = result.get("id")
        if not isinstance(photo_id, str) or not photo_id:
            # No feed post exists yet: an upload without a photo id is retryable.
            raise FacebookApiError(None, "upload returned no photo id")
        return photo_id

    def create_post(self, message: str, photo_ids: list[str]) -> str:
        data: dict[str, str] = {"message": message}
        if photo_ids:
            data["attached_media"] = json.dumps(
                [{"media_fbid": photo_id} for photo_id in photo_ids]
            )
        try:
            result = self._call_creation_with_rate_limit(
                f"{self._page_id}/feed",
                data=data,
                creation=True,
            )
        except FacebookApiError as exc:
            ambiguous_http = exc.http_status is not None and exc.http_status >= 500
            if ambiguous_http or exc.is_transient or exc.error_code in TRANSIENT_ERROR_CODES:
                raise FacebookUnknownOutcome(f"create outcome unknown: {exc}") from exc
            raise
        post_id = result.get("id")
        if not isinstance(post_id, str) or not post_id.strip():
            raise FacebookUnknownOutcome("create outcome unknown: no post id in response")
        return post_id

    def edit_post(self, post_id: str, message: str) -> None:
        self._call_idempotent(post_id, data={"message": message})

    def delete_post(self, post_id: str) -> None:
        self._call_idempotent(post_id, method="DELETE", not_found_ok=True)
