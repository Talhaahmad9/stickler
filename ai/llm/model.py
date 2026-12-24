"""The model, its settings, and when a failed request is sent again."""

import os
import time
from collections import deque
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
SETTINGS: dict[str, str | int] = {"thinking_level": "low", "max_output_tokens": 8192}
TIMEOUT_SECONDS = 60
MAX_WAIT_SECONDS = 60.0
# The waits after a timeout or a server error, so there is one more try than waits.
BUSY_WAITS = (5.0, 20.0, 60.0, 120.0, 300.0)
TRIES = 4  # the usual limit: someone may be waiting for the answer
PATIENT_TRIES = len(BUSY_WAITS) + 1  # for runs nobody is watching
# shortcut: a guess under the free tier's limit, counted per process only. Set it
# from the AI Studio rate limit page, and share it if two processes ever run.
REQUESTS_PER_MINUTE = 10
LIMITER = InMemoryRateLimiter(requests_per_second=REQUESTS_PER_MINUTE / 60)
# Under the free tier's 250,000 input tokens a minute, as sizes are estimates.
TOKENS_PER_MINUTE = 200_000


class ModelCallError(Exception):
    """No usable answer. The message never holds the API key."""


class DailyLimitReached(ModelCallError):
    """Google's limit for the day is used up: nothing more is sent today."""


def api_key() -> str:
    key = os.environ.get(KEY_SETTING, "")
    if not key:
        raise ModelCallError(f"{KEY_SETTING} is not set")
    return key


def gemini(**extra: Any) -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=MODEL,
        api_key=api_key(),
        timeout=TIMEOUT_SECONDS,
        max_retries=1,  # one request, no retry: send() decides
        use_interactions_api=False,
        **SETTINGS,
        **extra,
    )


class TokenBudget:
    """The estimated input tokens sent in the last 60 seconds."""

    # shortcut: counted per process only, like LIMITER.
    def __init__(self, limit: int | None = None) -> None:
        self.limit = limit  # None: TOKENS_PER_MINUTE
        self.sent: deque[tuple[float, int]] = deque()
        self.requests = 0  # every request sent, whether or not it got a reply
        self.waited = 0.0  # seconds spent waiting for the free limits

    def spend(self, tokens: int, sleep: Callable[[float], None]) -> None:
        """Waits until the request fits under the limit, then counts it."""
        limit = self.limit or TOKENS_PER_MINUTE
        if tokens >= limit:
            raise ModelCallError(f"about {tokens} tokens is too large to send")
        now = time.monotonic()
        while self.sent and self.sent[0][0] <= now - 60:
            self.sent.popleft()
        total = tokens + sum(spent for _, spent in self.sent)
        wait = 0.0
        for stamp, spent in self.sent:
            if total < limit:
                break
            total -= spent
            wait = stamp + 60 - now
        if wait:
            sleep(wait)
            self.waited += wait
        self.sent.append((time.monotonic(), tokens))
        self.requests += 1


BUDGET = TokenBudget()


def send(
    request: Callable[[], dict[str, Any]],
    sleep: Callable[[float], None],
    *,
    tokens: int,
    tries: int = TRIES,
) -> tuple[dict[str, Any], int]:
    """The reply and its time in ms. Sends again only where that can help: up to
    `tries` requests in all, and only once more for a rate limit."""
    busy_waits = iter(BUSY_WAITS)
    rate_limited = False
    attempt = 0
    while True:
        attempt += 1
        queued = time.monotonic()
        LIMITER.acquire()
        BUDGET.waited += time.monotonic() - queued
        BUDGET.spend(tokens, sleep)
        started = time.monotonic()
        try:
            reply = request()
        except Exception as error:  # noqa: BLE001 - classified, never swallowed
            limited = isinstance(error, GoogleRateLimitError)
            if isinstance(error, GoogleRateLimitError):
                asked = wait_for_rate_limit(error)
                wait, rate_limited = None if rate_limited else asked, True
            else:
                _check_busy(error)
                wait = next(busy_waits, None)
            if wait is None or attempt >= tries:
                times = "once" if attempt == 1 else f"{attempt} times"
                raise ModelCallError(f"failed {times}: {describe(error)}") from None
            print(f"sending again in {wait:.0f} s: {describe(error)}", flush=True)
            sleep(wait)
            if limited:
                BUDGET.waited += wait
        else:
            return reply, round((time.monotonic() - started) * 1000)


def _check_busy(error: Exception) -> None:
    """Raises ModelCallError unless it is a timeout or a server error."""
    # The library lets httpx's (or httpx2's) own timeout through unwrapped.
    timed_out = any(c.__name__ == "TimeoutException" for c in type(error).__mro__)
    if not (timed_out or isinstance(error, GoogleAPIError | GoogleTimeoutError)):
        raise ModelCallError(describe(error)) from None


def wait_for_rate_limit(error: GoogleRateLimitError) -> float:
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
        raise DailyLimitReached(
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


def describe(error: Exception) -> str:
    cause = error.__cause__ or error
    parts = [
        type(error).__name__,
        str(getattr(cause, "code", "") or ""),
        str(getattr(cause, "message", "") or ""),
    ]
    text = " ".join(part for part in parts if part)
    key = os.environ.get(KEY_SETTING, "")
    return text.replace(key, "[hidden]") if key else text
