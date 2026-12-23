"""The model, its settings, and when a failed request is sent again."""

import os
import time
from collections.abc import Callable
from typing import Any

from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import (
    GoogleAPIError,
    GoogleRateLimitError,
    GoogleTimeoutError,
)

# Our own name, so a key already set for other tools cannot override ours.
KEY_SETTING = "STICKLER_GEMINI_API_KEY"
MODEL = "gemini-3.5-flash-lite"
# Everything here can change an answer, so it is part of the saved answer's key.
# No temperature: Google advises keeping the default for Gemini 3.
SETTINGS: dict[str, str | int] = {"thinking_level": "low", "max_output_tokens": 4096}
TIMEOUT_SECONDS = 60
MAX_WAIT_SECONDS = 60.0
# For a timeout or a server error, where the reply asks for no particular wait.
SHORT_WAIT_SECONDS = 5.0
# shortcut: a guess under the free tier's limit, counted per process only. Set it
# from the AI Studio rate limit page, and share it if two processes ever run.
REQUESTS_PER_MINUTE = 10
LIMITER = InMemoryRateLimiter(requests_per_second=REQUESTS_PER_MINUTE / 60)


class ModelCallError(Exception):
    """No usable answer. The message never holds the API key."""


def gemini(**extra: Any) -> ChatGoogleGenerativeAI:
    key = os.environ.get(KEY_SETTING, "")
    if not key:
        raise ModelCallError(f"{KEY_SETTING} is not set")
    return ChatGoogleGenerativeAI(
        model=MODEL,
        api_key=key,
        timeout=TIMEOUT_SECONDS,
        max_retries=1,  # one request, no retry: send() decides
        use_interactions_api=False,
        **SETTINGS,
        **extra,
    )


def send(
    request: Callable[[], dict[str, Any]], sleep: Callable[[float], None]
) -> tuple[dict[str, Any], int]:
    """The reply and its time in ms. Retries once, only where that can help."""
    retried = False
    while True:
        LIMITER.acquire()
        started = time.monotonic()
        try:
            reply = request()
        except Exception as error:  # noqa: BLE001 - classified, never swallowed
            wait = _wait_before_retry(error)
            if retried:
                raise ModelCallError(f"failed twice: {_describe(error)}") from None
            retried = True
            sleep(wait)
        else:
            return reply, round((time.monotonic() - started) * 1000)


def _wait_before_retry(error: Exception) -> float:
    """Raises ModelCallError if trying again is wrong."""
    if isinstance(error, GoogleRateLimitError):
        return _wait_for_rate_limit(error)
    # The library lets httpx's (or httpx2's) own timeout through unwrapped.
    timed_out = any(c.__name__ == "TimeoutException" for c in type(error).__mro__)
    if timed_out or isinstance(error, GoogleAPIError | GoogleTimeoutError):
        return SHORT_WAIT_SECONDS
    raise ModelCallError(_describe(error)) from None


def _wait_for_rate_limit(error: GoogleRateLimitError) -> float:
    body = getattr(error.__cause__, "details", None)
    inner = body.get("error") if isinstance(body, dict) else None
    details = inner.get("details") if isinstance(inner, dict) else None
    entries = [d for d in details or [] if isinstance(d, dict)]
    quotas = [
        str(violation.get("quotaId", ""))
        for entry in entries
        for violation in entry.get("violations") or []
        if isinstance(violation, dict)
    ]
    if any("PerDay" in quota for quota in quotas):
        raise ModelCallError(
            "the daily limit is used up; it resets at midnight Pacific time"
        ) from None
    if not quotas or not all("PerMinute" in quota for quota in quotas):
        raise ModelCallError(
            "too many requests, and the reply does not say which limit: stopping"
        ) from None
    for entry in entries:
        delay = str(entry.get("retryDelay", "")).removesuffix("s")
        if delay.replace(".", "", 1).isdecimal():
            return min(float(delay), MAX_WAIT_SECONDS)
    return MAX_WAIT_SECONDS


def _describe(error: Exception) -> str:
    cause = error.__cause__ or error
    parts = [
        type(error).__name__,
        str(getattr(cause, "code", "") or ""),
        str(getattr(cause, "message", "") or ""),
    ]
    text = " ".join(part for part in parts if part)
    key = os.environ.get(KEY_SETTING, "")
    return text.replace(key, "[hidden]") if key else text
