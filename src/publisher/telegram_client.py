"""Telegram Bot API text client (TZ sections 4.1, 6.4, 6.5).

Creation calls are never blindly retried after a transport failure: the post may
already exist, so ``sendMessage`` raises :class:`TelegramUnknownOutcome` and the
planner records ``unknown_outcome`` instead of risking a duplicate.

A definitive ``429 Too Many Requests`` is different: the post was **not**
created, so the client waits ``retry_after`` and resends a few times (otherwise
every bulk rebuild of the day set would freeze several posts). Idempotent calls
(edit/delete) retry up to 3 times with backoff in the same way.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

import requests

from publisher.errors import PublisherError

API_BASE = "https://api.telegram.org/bot"


class TelegramApiError(PublisherError):
    """Definitive Telegram API error (HTTP/Telegram returned an answer)."""

    def __init__(
        self, error_code: int | None, description: str, retry_after: int | None = None
    ) -> None:
        super().__init__(f"telegram {error_code}: {description}")
        self.error_code = error_code
        self.description = description
        self.retry_after = retry_after


class TelegramUnknownOutcome(PublisherError):
    """Creation outcome unknown (timeout/transport loss); do not resend."""


class TelegramTextClient(Protocol):
    """Minimal post surface used by the planner (texts and photos)."""

    def send_message(self, text: str, *, disable_notification: bool = False) -> str:
        """Publish a new text post; return its message id as string."""
        ...

    def edit_message(self, remote_id: str, text: str) -> None:
        """Edit an existing text post."""
        ...

    def send_photo(
        self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
    ) -> str:
        """Publish a new photo post; return its message id as string."""
        ...

    def edit_caption(self, remote_id: str, caption: str) -> None:
        """Edit the caption of an existing photo post."""
        ...

    def pin_message(self, remote_id: str) -> None:
        """Pin a post at the top of the channel."""
        ...

    def delete_message(self, remote_id: str) -> None:
        """Delete a post (idempotent helper for rollovers)."""
        ...


class RealTelegramClient:
    """Bot API client with 1 s pacing and 429 handling."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        session: requests.Session | None = None,
        min_interval_s: float = 1.0,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base = f"{API_BASE}{bot_token}/"
        self._chat_id = chat_id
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

    def _parse_result(self, response: Any, *, creation: bool) -> Any:
        try:
            body = response.json()
        except ValueError as exc:
            if creation:
                raise TelegramUnknownOutcome("send outcome unknown: unreadable response") from exc
            raise TelegramApiError(response.status_code, "unreadable response") from exc
        if isinstance(body, dict) and body.get("ok") is True:
            return body.get("result")
        error_code = body.get("error_code") if isinstance(body, dict) else None
        description = body.get("description", "") if isinstance(body, dict) else ""
        params = body.get("parameters") if isinstance(body, dict) else None
        retry_after = params.get("retry_after") if isinstance(params, dict) else None
        raise TelegramApiError(
            error_code if isinstance(error_code, int) else response.status_code,
            str(description)[:200],
            retry_after if isinstance(retry_after, int) else None,
        )

    def _call_once(self, method: str, payload: dict[str, Any], *, creation: bool) -> Any:
        self._pace()
        try:
            response = self._session.post(
                self._base + method,
                json=payload,
                timeout=30,
                headers={"User-Agent": "publisher-svitlosk2"},
            )
        except requests.RequestException as exc:
            if creation:
                raise TelegramUnknownOutcome(
                    f"send outcome unknown: {exc.__class__.__name__}"
                ) from exc
            raise
        return self._parse_result(response, creation=creation)

    def _call_idempotent(self, method: str, payload: dict[str, Any]) -> Any:
        delays = (1.0, 2.0, 4.0)
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                return self._call_once(method, payload, creation=False)
            except TelegramApiError as exc:
                last_error = exc
                wait = self._rate_limit_wait(exc)
                if wait is not None:
                    self._sleep(float(wait))
                    continue
                raise
            except requests.RequestException as exc:
                last_error = exc
                if attempt < 2:
                    self._sleep(delays[attempt])
        assert last_error is not None
        if isinstance(last_error, requests.RequestException):
            raise TelegramApiError(
                None, f"transport failure after retries: {last_error.__class__.__name__}"
            ) from last_error
        raise last_error

    @staticmethod
    def _rate_limit_wait(exc: TelegramApiError) -> int | None:
        """Seconds to wait for a retryable 429, or None when it is not a 429."""
        if exc.error_code == 429 and exc.retry_after is not None:
            return exc.retry_after
        return None

    def _call_creation(self, method: str, payload: dict[str, Any], *, attempts: int = 3) -> Any:
        """Create a post, waiting out a definitive 429 ``retry_after``.

        A 429 means the post was not created, so resending cannot duplicate it;
        transport failures are still ``TelegramUnknownOutcome`` (see module doc).
        """
        for attempt in range(attempts):
            try:
                return self._call_once(method, payload, creation=True)
            except TelegramApiError as exc:
                wait = self._rate_limit_wait(exc)
                if attempt + 1 < attempts and wait is not None:
                    self._sleep(float(wait))
                    continue
                raise
        raise TelegramApiError(None, "creation retries exhausted")

    def send_message(self, text: str, *, disable_notification: bool = False) -> str:
        payload: dict[str, Any] = {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if disable_notification:
            payload["disable_notification"] = True
        result = self._call_creation("sendMessage", payload)
        if not isinstance(result, dict) or "message_id" not in result:
            raise TelegramUnknownOutcome("send outcome unknown: no message_id in response")
        return str(result["message_id"])

    def edit_message(self, remote_id: str, text: str) -> None:
        self._call_idempotent(
            "editMessageText",
            {
                "chat_id": self._chat_id,
                "message_id": int(remote_id),
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )

    def delete_message(self, remote_id: str) -> None:
        self._call_idempotent(
            "deleteMessage",
            {"chat_id": self._chat_id, "message_id": int(remote_id)},
        )

    def send_photo(
        self, photo_bytes: bytes, caption: str, *, disable_notification: bool = False
    ) -> str:
        attempts = 3
        data: dict[str, str] = {
            "chat_id": self._chat_id,
            "caption": caption,
            "parse_mode": "HTML",
        }
        if disable_notification:
            data["disable_notification"] = "true"
        for attempt in range(attempts):
            self._pace()
            try:
                response = self._session.post(
                    self._base + "sendPhoto",
                    data=data,
                    files={"photo": ("image.png", photo_bytes, "image/png")},
                    timeout=30,
                    headers={"User-Agent": "publisher-svitlosk2"},
                )
            except requests.RequestException as exc:
                raise TelegramUnknownOutcome(
                    f"send photo outcome unknown: {exc.__class__.__name__}"
                ) from exc
            try:
                result = self._parse_result(response, creation=True)
            except TelegramApiError as exc:
                wait = self._rate_limit_wait(exc)
                if attempt + 1 < attempts and wait is not None:
                    self._sleep(float(wait))
                    continue
                raise
            if not isinstance(result, dict) or "message_id" not in result:
                raise TelegramUnknownOutcome(
                    "send photo outcome unknown: no message_id in response"
                )
            return str(result["message_id"])
        raise TelegramApiError(None, "photo creation retries exhausted")

    def edit_caption(self, remote_id: str, caption: str) -> None:
        self._call_idempotent(
            "editMessageCaption",
            {
                "chat_id": self._chat_id,
                "message_id": int(remote_id),
                "caption": caption,
                "parse_mode": "HTML",
            },
        )

    def pin_message(self, remote_id: str) -> None:
        self._call_idempotent(
            "pinChatMessage",
            {"chat_id": self._chat_id, "message_id": int(remote_id), "disable_notification": True},
        )
