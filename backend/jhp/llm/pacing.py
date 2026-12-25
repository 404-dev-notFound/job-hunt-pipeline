"""How patiently and how fast a provider is called. Every number is here.

A CallPolicy says how long one call may take and how it waits between attempts; a Pacer limits how many requests run at
once and how close together they start. Neither knows what a "send" is, so a streaming send can use both unchanged.
"""
from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from time import monotonic


@dataclass(frozen=True)
class CallPolicy:
    waits_s: tuple[float, ...]  # before attempt 2, 3, ...
    jitter: float  # each wait varies by this share, up and down
    retry_after_cap_s: float
    send_s: float  # one answer: all attempts and the fallback together
    total_s: float  # the answer and its repair together; below the worker's 300 s task limit, which would hide the error
    attempt_s: float = math.inf
    reserve_s: float = 0.0  # kept back for the fallback model
    last_try_s: float = 10.0  # with less time than this left, another attempt could not finish
    rate_limited_wait_s: float = 0.0  # after a 429 that names no delay: limits are counted per minute
    resend_timeouts: bool = False  # one request without an answer may be sent again; the lost one is booked as if billed


def default_policy(timeout_s: float) -> CallPolicy:
    return CallPolicy(waits_s=(0.5, 1.0), jitter=0.5, retry_after_cap_s=30.0, send_s=timeout_s, total_s=280.0)


# Gemini answers 503 "high demand" while Google has no capacity for a model. That is not our rate limit (429), and it often
# passes within a minute or two, so the waits are long. The fallback model is used only when this time is over.
# A good answer took 2 to 32 s. A request that takes longer than attempt_s hangs (it would do so for as long as we let it):
# it is given up and sent again to the same model.
GEMINI_BACKGROUND = CallPolicy(waits_s=(5.0, 15.0, 45.0, 90.0), jitter=0.25, retry_after_cap_s=120.0, send_s=260.0, total_s=260.0,
                               attempt_s=60.0, reserve_s=60.0, last_try_s=20.0, rate_limited_wait_s=60.0, resend_timeouts=True)
GEMINI_USER_WAITS = replace(GEMINI_BACKGROUND, send_s=150.0, total_s=150.0, attempt_s=50.0)
USER_WAITS_PROMPTS = frozenset({"parse_cv", "propose_template"})
GEMINI_MAX_CONCURRENT = 2
GEMINI_MIN_SPACING_S = 1.0


def gemini_policy(prompt_name: str) -> CallPolicy:
    return GEMINI_USER_WAITS if prompt_name in USER_WAITS_PROMPTS else GEMINI_BACKGROUND


call_time_limit: ContextVar[float | None] = ContextVar("jhp_llm_call_time_limit", default=None)


@contextmanager
def limit_call_time(seconds: float) -> Iterator[None]:
    """Calls made inside take at most `seconds` each: for a task that makes several calls within one task limit."""
    token = call_time_limit.set(seconds)
    try:
        yield
    finally:
        call_time_limit.reset(token)


class Pacer:
    """At most `max_concurrent` requests at a time, their starts at least `spacing_s` apart."""

    def __init__(self, max_concurrent: int, spacing_s: float, clock: Callable[[], float] = monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._max, self._spacing_s, self._clock, self._sleep = max_concurrent, spacing_s, clock, sleep
        self._next_start = -math.inf
        self._loop: asyncio.AbstractEventLoop | None = None
        self._slots = asyncio.Semaphore(max_concurrent)

    def delay(self) -> float:
        """Seconds until the next start is allowed, as things stand now."""
        return max(0.0, self._next_start - self._clock())

    def hold(self, seconds: float) -> None:
        self._next_start = max(self._next_start, self._clock() + seconds)

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        loop = asyncio.get_running_loop()
        if loop is not self._loop:  # a semaphore belongs to the event loop it was first waited on
            self._loop, self._slots = loop, asyncio.Semaphore(self._max)
        async with self._slots:
            now = self._clock()
            start = max(now, self._next_start)
            self._next_start = start + self._spacing_s  # reserved before sleeping: two waiters never share a start
            if start > now:
                await self._sleep(start - now)
            yield


_shared: dict[str, Pacer] = {}


def shared_pacer(provider_id: str) -> Pacer | None:
    """One pacer per provider for the whole process: a provider object lives for a single call only."""
    if provider_id != "gemini":
        return None
    return _shared.setdefault(provider_id, Pacer(GEMINI_MAX_CONCURRENT, GEMINI_MIN_SPACING_S))
