"""Keeps the app inside Google's rate limits, per model: requests and input tokens per minute, requests per day.

Google counts per project and model; the daily count starts again at midnight Pacific time. The real numbers are only on
the owner's dashboard (https://aistudio.google.com/rate-limit). catalog.json (`gemini_limits`) has those of a free key as
seen in December 2026, and JHP_GEMINI_LIMITS replaces them:

    JHP_GEMINI_LIMITS="gemini-3.8-flash=10/250000/250, gemini-3.1-flash-lite=15/250000/1000"

(requests per minute / input tokens per minute / requests per day, as the dashboard shows them; the app itself stays a
little below). A minute limit only delays a request. A used-up day is an error that never counts against a job.

Daily requests are counted in the ai_usage ledger (zero-cost rows, one per request that left this machine, failed ones
included), so a restart does not forget them.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from time import monotonic
from typing import Protocol
from zoneinfo import ZoneInfo

from contracts.models import Tier
from contracts.ports import SettingsRepo

from jhp.llm.attempts import ATTEMPT_MARK
from jhp.llm.catalog import load_catalog, model_for_tier
from jhp.llm.errors import ProviderError
from jhp.llm.pacing import GEMINI_MAX_CONCURRENT, Pacer

log = logging.getLogger("jhp.llm")
LIMITS_ENV = "JHP_GEMINI_LIMITS"
PACIFIC = ZoneInfo("America/Los_Angeles")
MINUTE_S = 60.0
MINUTE_MARGIN, DAY_MARGIN = 0.8, 0.9  # the project may be shared with other tools, and Google promises no exact limit
CALLS_PER_PREPARED_JOB = 7  # two postings screened and scored for each one prepared, its CV and two drafts
SINGLE_FILE_BELOW_RPM = 10  # scarce models: one request at a time
_ENTRY = re.compile(r"([a-z0-9][a-z0-9.-]{0,79})\s*=\s*(\d{1,9})\s*/\s*(\d{1,12})\s*/\s*(\d{1,9})")


@dataclass(frozen=True)
class ModelLimits:
    rpm: int
    tpm: int
    rpd: int


def with_margin(limits: ModelLimits) -> ModelLimits:
    return ModelLimits(max(1, int(limits.rpm * MINUTE_MARGIN)), max(1, int(limits.tpm * MINUTE_MARGIN)),
                       max(1, int(limits.rpd * DAY_MARGIN)))


def limits_from(raw: str | None) -> dict[str, ModelLimits]:
    """The catalog's limits with the entries of JHP_GEMINI_LIMITS on top. An entry that cannot be read is an error: a silent
    default would hide a typing mistake."""
    limits = {model: ModelLimits(**row) for model, row in load_catalog().gemini_limits.items()}
    for entry in filter(None, (part.strip() for part in (raw or "").split(","))):
        match = _ENTRY.fullmatch(entry)
        numbers = [int(n) for n in match.groups()[1:]] if match else []
        if match is None or min(numbers) < 1:
            raise ValueError(f"{LIMITS_ENV}: write model=requests per minute/input tokens per minute/requests per day")
        limits[match.group(1)] = ModelLimits(*numbers)
    return limits


def limits_from_env(env: Mapping[str, str]) -> dict[str, ModelLimits]:
    """The worker must start whatever is in the variable: a mistake is loud in the log, and the free-key limits apply."""
    try:
        return limits_from(env.get(LIMITS_ENV))
    except ValueError as exc:
        log.error("%s; the limits of a free key are used", exc)
        return limits_from(None)


def pacific_midnights(now: datetime) -> tuple[datetime, datetime]:
    """(start of the current Pacific day, start of the next one), in UTC."""
    today = now.astimezone(PACIFIC).date()
    start, end = (datetime.combine(day, time.min, tzinfo=PACIFIC).astimezone(timezone.utc) for day in (today, today + timedelta(days=1)))
    return start, end


class RequestLedger(Protocol):
    def record(self, *, run_step_id: int | None, provider: str, model: str, tier: str, tokens_in: int, tokens_out: int,
               tokens_cached: int, est_cost_usd: float) -> None: ...

    def requests_since(self, since: datetime, provider: str, model: str) -> int: ...

    def last_request(self, provider: str, model: str) -> datetime | None: ...


class Governor:
    """One per process. Every Gemini request passes through slot(), which waits; only a used-up day is an error."""

    def __init__(self, ledger: RequestLedger, limits: Mapping[str, ModelLimits], now: Callable[[], datetime],
                 clock: Callable[[], float] = monotonic, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._ledger, self._now, self._clock, self._sleep = ledger, now, clock, sleep
        self._limits = {model: with_margin(row) for model, row in limits.items()}
        self._pacers: dict[str, Pacer] = {}
        self._tokens: dict[str, deque[tuple[float, int]]] = defaultdict(deque)  # (start, input tokens) of the last minute
        self._running: dict[str, int] = defaultdict(int)
        self._told_empty: dict[str, datetime] = {}  # Google itself said the day is used up, until this moment

    def limits_of(self, model: str) -> ModelLimits:
        return self._limits.get(model) or self._limits["default"]

    def remaining_today(self, model: str) -> int:
        start, _ = pacific_midnights(self._now())
        if self._told_empty.get(model, start) > self._now():
            return 0
        used = self._ledger.requests_since(start, "gemini", _counted(model)) + self._running[model]
        return max(0, self.limits_of(model).rpd - used)

    def day_is_used_up(self, model: str) -> None:
        """Google answered 429 for the daily limit: its count is the true one (other tools may share the project)."""
        self._told_empty[model] = pacific_midnights(self._now())[1]

    def hold(self, model: str, seconds: float) -> None:
        """Google answered 429 for a minute limit we did not expect: nobody calls this model before the time is over."""
        self._pacer(model).hold(seconds)

    @asynccontextmanager
    async def slot(self, model: str, tokens: int, ends: float) -> AsyncIterator[None]:
        """Entered when one request with `tokens` input tokens may start; `ends` is when the caller runs out of time."""
        pacer = self._pacer(model)
        self._check(model, tokens, pacer, ends)
        self._running[model] += 1  # from here on it counts, so that waiting requests cannot overdraw the day together
        try:
            async with pacer.slot():
                while (delay := self._token_delay(model, tokens)) > 0:
                    await self._sleep(delay)
                if self._clock() >= ends:
                    raise no_time_left()
                self._tokens[model].append((self._clock(), tokens))
                yield
        finally:
            self._running[model] -= 1

    def count(self, model: str, tier: str) -> None:
        """One request reached Google, whatever the answer was."""
        self._ledger.record(run_step_id=None, provider="gemini", model=_counted(model), tier=tier, tokens_in=0, tokens_out=0,
                            tokens_cached=0, est_cost_usd=0.0)

    def _check(self, model: str, tokens: int, pacer: Pacer, ends: float) -> None:
        if self.remaining_today(model) == 0:
            raise quota_exhausted(pacific_midnights(self._now())[1])
        delay = max(pacer.delay(), self._token_delay(model, tokens))
        if self._clock() + delay >= ends:
            raise no_time_left()
        if delay > 0:
            log.info("llm rate limit wait provider=gemini model=%s wait_s=%.1f", model, delay)

    def _pacer(self, model: str) -> Pacer:
        if model not in self._pacers:
            rpm = self.limits_of(model).rpm
            spacing = MINUTE_S / rpm
            in_flight = 1 if rpm < SINGLE_FILE_BELOW_RPM else GEMINI_MAX_CONCURRENT
            self._pacers[model] = pacer = Pacer(in_flight, spacing, self._clock, self._sleep)
            last = self._ledger.last_request("gemini", _counted(model))  # by an earlier worker process
            if last is not None:
                pacer.hold(min(spacing, spacing - (self._now() - last).total_seconds()))
        return self._pacers[model]

    def _token_delay(self, model: str, tokens: int) -> float:
        recent, now = self._tokens[model], self._clock()
        while recent and recent[0][0] <= now - MINUTE_S:
            recent.popleft()
        used, delay = sum(n for _, n in recent), 0.0
        for start, n in recent:  # let old requests leave the minute until this one fits (alone it always does)
            if used + tokens <= self.limits_of(model).tpm:
                break
            delay, used = start + MINUTE_S - now, used - n
        return delay


@dataclass(frozen=True)
class DailyPlan:
    jobs: int  # prepared jobs a day the requests are enough for
    better_cvs: int  # how many of their CVs the better model can write


class DailyCalls:
    """What is left of the provider's day, for the run planner and the key test. None = this provider has no daily count."""

    def __init__(self, governor: Governor, settings: SettingsRepo) -> None:
        self._governor, self._settings = governor, settings

    def _is_gemini(self) -> bool:
        return self._settings.get().ai.provider == "gemini"

    def _volume_models(self, tier: Tier) -> set[str]:
        ai = self._settings.get().ai
        return {model_for_tier(tier, ai.models, ai.quality_opus, "gemini"), *load_catalog().fallback_models("gemini")}

    def remaining(self, tier: Tier = Tier.SCORE) -> int | None:
        if not self._is_gemini():
            return None
        return sum(self._governor.remaining_today(model) for model in self._volume_models(tier))

    def plan(self) -> DailyPlan:
        """For a full day of a Gemini key. The second small model is a spare and is not promised."""
        volume = self._governor.limits_of(load_catalog().default_models("gemini")[Tier.SCORE]).rpd
        better, keep_free = load_catalog().better_model("gemini", "tailor", Tier.TAILOR, load_catalog().default_models("gemini")[Tier.TAILOR]) or ("", 0)
        cvs = max(0, self._governor.limits_of(better).rpd - keep_free) if better else 0
        jobs = volume // CALLS_PER_PREPARED_JOB
        return DailyPlan(jobs=jobs, better_cvs=min(jobs, cvs))


def _counted(model: str) -> str:
    return f"{model}{ATTEMPT_MARK}"


def no_time_left() -> ProviderError:
    return ProviderError("rate_limited", "the per-minute limit leaves no time for this request now")


def quota_exhausted(resets_at: datetime) -> ProviderError:
    return ProviderError("rate_limited", "Gemini's daily limit for this key is used up; it resets at midnight Pacific time "
                         f"({resets_at.astimezone(timezone.utc):%H:%M} UTC)", quota_resets_at=resets_at)
