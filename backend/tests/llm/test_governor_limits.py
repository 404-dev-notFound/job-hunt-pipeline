"""The app stays inside Google's per-minute and per-day limits by waiting, and stops cleanly when the day is used up."""
import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from contracts.models import Tier
from contracts.ports import LLMError

from jhp.llm.errors import stored_code
from jhp.llm.governor import DailyCalls, DailyPlan, Governor, ModelLimits, limits_from, limits_from_env, pacific_midnights
from jhp.llm.ledger import UsageLedger
from jhp.llm.providers.gemini import GeminiProvider
from tests.llm.fake_gemini import BUSY, FLASH, LITE, SPARE, FakeGemini, answer
from tests.llm.helpers import CANARY_GEMINI, GOOD_TRIAGE, FakeSecrets, FakeSettings, json_response, make_request, usage_rows

GOOD = (2, answer(GOOD_TRIAGE))
NOON = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)  # 12:00 in Los Angeles
ALL_LITE = {t: LITE for t in Tier}
PLENTY = 10**9


class Time:
    """One fake time for the wall clock, the monotonic clock and sleep."""

    def __init__(self, start=NOON):
        self.start, self.passed = start, 0.0

    def now(self):
        return self.start + timedelta(seconds=self.clock())

    def clock(self):
        return self.passed

    async def sleep(self, seconds):
        self.passed += seconds


class ApiTime(Time):
    """The time of a FakeGemini, so that its slow answers move the wall clock too."""

    def __init__(self, api, start=NOON):
        super().__init__(start)
        self.api = api

    def clock(self):
        return self.api.now

    async def sleep(self, seconds):
        await self.api.sleep(seconds)


def governor(engine, time, limits=None):
    table = limits_from("") | {model: ModelLimits(*row) for model, row in (limits or {}).items()}
    return Governor(UsageLedger(engine, time), table, time.now, time.clock, time.sleep)


def pass_one(gov, model, tokens=10, ends=1e9):
    async def go():
        async with gov.slot(model, tokens, ends):
            gov.count(model, "score")

    asyncio.run(go())


def test_starts_are_spread_over_the_minute_below_the_limit(engine):
    for model, spacing in ((LITE, 5.0), (FLASH, 15.0)):  # 80% of 15 and of 5 requests per minute
        time = Time()
        gov, starts = governor(engine, time), []
        for _ in range(4):
            pass_one(gov, model)
            starts.append(time.passed)
        assert [b - a for a, b in zip(starts, starts[1:], strict=False)] == pytest.approx([spacing] * 3)


def test_the_scarce_model_runs_one_request_at_a_time_and_the_others_two(engine):
    async def peak(gov, model):
        running, most = 0, 0

        async def one():
            nonlocal running, most
            async with gov.slot(model, 1, 1e9):
                running += 1
                most = max(most, running)
                await asyncio.sleep(0.01)
                running -= 1

        await asyncio.gather(*(one() for _ in range(6)))
        return most

    gov = governor(engine, Time())
    assert asyncio.run(peak(gov, FLASH)) == 1 and asyncio.run(peak(gov, LITE)) == 2


def test_input_tokens_per_minute_delay_and_an_oversized_request_runs_alone(engine):
    time = Time()
    gov = governor(engine, time, {"m": (PLENTY, 1250, PLENTY)})  # 80%: 1000 tokens
    pass_one(gov, "m", 600)
    pass_one(gov, "m", 400)
    assert time.passed < 1
    pass_one(gov, "m", 100)
    assert time.passed == pytest.approx(60, abs=0.1)
    pass_one(gov, "m", 5000)
    assert time.passed == pytest.approx(120, abs=0.1)


def test_a_restarted_worker_keeps_the_distance_to_the_last_request(engine):
    time = Time()
    pass_one(governor(engine, time), FLASH)
    time.passed += 4
    pass_one(governor(engine, time), FLASH)
    assert time.passed == pytest.approx(15)
    time.passed += 3600
    pass_one(governor(engine, time), FLASH)
    assert time.passed == pytest.approx(3615)


def test_the_daily_count_survives_a_restart_and_starts_again_at_pacific_midnight(engine):
    time = Time()
    for _ in range(18):  # 90% of 20
        pass_one(governor(engine, time), FLASH)
    fresh = governor(engine, time)
    assert fresh.remaining_today(FLASH) == 0 and fresh.remaining_today(LITE) == 450
    with pytest.raises(LLMError) as err:
        pass_one(fresh, FLASH)
    assert stored_code(err.value) == "quota_exhausted" and "resets at midnight Pacific time (08:00 UTC)" in str(err.value)
    time.passed = 11.9 * 3600  # still the same day in Los Angeles, already the next one in UTC
    assert fresh.remaining_today(FLASH) == 0
    time.passed = 12 * 3600.0
    assert fresh.remaining_today(FLASH) == 18


@pytest.mark.parametrize(("now", "hours"), [
    (datetime(2026, 12, 25, 7, 59, tzinfo=timezone.utc), 24), (datetime(2027, 3, 14, 12, 0, tzinfo=timezone.utc), 23),
    (datetime(2027, 11, 7, 12, 0, tzinfo=timezone.utc), 25)])
def test_the_pacific_day_follows_daylight_saving(now, hours):
    start, end = pacific_midnights(now)
    assert start <= now < end and end - start == timedelta(hours=hours)


@pytest.mark.parametrize("raw", ["gemini-3.8-flash=10", "gemini-3.8-flash=0/1/1", "=1/2/3", "a=1/2/x"])
def test_limits_that_cannot_be_read_are_refused(raw):
    with pytest.raises(ValueError, match="JHP_GEMINI_LIMITS"):
        limits_from(raw)


def test_the_owners_numbers_replace_those_of_a_free_key():
    limits = limits_from("gemini-3.8-flash = 1000/2000000/10000 , other-model=1/2/3")
    assert limits[FLASH] == ModelLimits(1000, 2000000, 10000) and limits["other-model"] == ModelLimits(1, 2, 3)
    free = limits_from(None)
    assert free[LITE] == free[SPARE] == ModelLimits(15, 250000, 500) and free[FLASH] == ModelLimits(5, 250000, 20)


# --------------------------------------------------------------------------- inside the provider


def provider(api, gov, models=None):
    return GeminiProvider(models=models or ALL_LITE, transport=api.transport, sleep=api.sleep, governor=gov,
                          secrets=FakeSecrets({"ai:gemini": CANARY_GEMINI}), rng=lambda: 0.5, clock=lambda: api.now)


def ask(api, gov, prompt="triage", tier=Tier.SCORE, models=None):
    req = make_request(tier=tier).model_copy(update={"prompt_name": prompt})
    return asyncio.run(provider(api, gov, models).complete(req))


def used(engine, model):
    return [r["model"] for r in usage_rows(engine)].count(f"{model}:attempt")


def names(api):
    return [m for m, _ in api.calls]


def test_a_run_of_ten_postings_never_starts_more_than_twelve_requests_a_minute(engine):
    api = FakeGemini(lite=[GOOD])
    gov, ends = governor(engine, ApiTime(api)), []
    for _ in range(10):
        ask(api, gov)
        ends.append(api.now)
    assert min(b - a for a, b in zip(ends, ends[1:], strict=False)) >= 5
    assert used(engine, LITE) == 10 and set(names(api)) == {LITE}


def test_the_day_runs_out_in_the_middle_of_a_run_and_the_second_small_model_goes_on(engine):
    api = FakeGemini(lite=[GOOD], spare=[GOOD])
    gov = governor(engine, ApiTime(api), {LITE: (15, PLENTY, 4), SPARE: (15, PLENTY, 5)})  # 90%: 3 and 4 a day
    assert [ask(api, gov).model for _ in range(7)] == [LITE] * 3 + [SPARE] * 4
    sent = len(api.calls)
    with pytest.raises(LLMError) as err:
        ask(api, gov)
    assert stored_code(err.value) == "quota_exhausted" and err.value.code == "rate_limited" and len(api.calls) == sent


def test_cvs_get_the_better_model_until_only_the_reserve_is_left(engine):
    api = FakeGemini(flash=[GOOD], lite=[GOOD])
    gov = governor(engine, ApiTime(api))
    answered = [ask(api, gov, "tailor", Tier.TAILOR).model for _ in range(16)]
    assert answered == [FLASH] * 14 + [LITE] * 2 and gov.remaining_today(FLASH) == 4


@pytest.mark.parametrize("prompt", ["answers", "cover", "outreach"])
def test_drafts_leave_the_better_model_to_the_cvs(engine, prompt):
    api = FakeGemini(lite=[GOOD])
    gov = governor(engine, ApiTime(api))
    assert ask(api, gov, prompt, Tier.TAILOR).model == LITE and FLASH not in names(api) and gov.remaining_today(FLASH) == 18


@pytest.mark.parametrize("prompt", ["triage", "evaluate", "parse_cv", "propose_template"])
def test_everything_else_never_touches_the_scarce_model(engine, prompt):
    api = FakeGemini(lite=[GOOD])
    assert ask(api, governor(engine, ApiTime(api)), prompt).model == LITE and FLASH not in names(api)


def test_a_model_the_user_chose_for_the_tier_is_respected(engine):
    api = FakeGemini(spare=[GOOD])
    assert ask(api, governor(engine, ApiTime(api)), "tailor", Tier.TAILOR, ALL_LITE | {Tier.TAILOR: SPARE}).model == SPARE
    assert names(api) == [SPARE]


def test_every_request_that_left_is_counted_even_a_failed_one(engine):
    api = FakeGemini(lite=[BUSY, "deadline", GOOD])
    gov = governor(engine, ApiTime(api))
    assert ask(api, gov).model == LITE and used(engine, LITE) == 3 and gov.remaining_today(LITE) == 447


def test_a_request_that_never_left_is_not_counted(engine):
    api = FakeGemini(lite=[(1, httpx.ConnectError("no route")), GOOD])
    ask(api, governor(engine, ApiTime(api)))
    assert used(engine, LITE) == 1


def quota(quota_id, delay=None):
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]}]
    if delay:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})
    return (1, json_response({"error": {"code": 429, "message": "quota", "details": details}}, 429, lib=httpx))


def test_google_saying_the_day_is_used_up_is_believed_at_once(engine):
    """The project may be shared with other tools, so Google can run out before our own count does."""
    api = FakeGemini(lite=[quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "20s")], spare=[GOOD])
    gov = governor(engine, ApiTime(api))
    assert ask(api, gov).model == SPARE and names(api) == [LITE, SPARE] and gov.remaining_today(LITE) == 0
    assert ask(api, gov).model == SPARE and names(api).count(LITE) == 1


@pytest.mark.parametrize(("delay", "waited"), [(None, 60), ("33s", 33)])
def test_a_minute_limit_we_did_not_expect_is_waited_out(engine, delay, waited):
    api = FakeGemini(lite=[quota("GenerateRequestsPerMinutePerProjectPerModel", delay), GOOD])
    gov = governor(engine, ApiTime(api))
    assert ask(api, gov).model == LITE
    assert len(api.calls) == 2 and api.now >= waited + 2


def test_a_held_model_is_not_called_by_anyone_before_the_time_is_over(engine):
    time = Time()
    gov = governor(engine, time)
    gov.hold(LITE, 40)
    with pytest.raises(LLMError) as err:
        pass_one(gov, LITE, ends=30)
    assert err.value.code == "rate_limited" and time.passed == 0
    pass_one(gov, LITE)
    assert time.passed == 40


def test_a_cancelled_request_is_counted_and_frees_its_place(engine):
    api = FakeGemini(lite=[GOOD])

    class Hang(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            await asyncio.Event().wait()

    api.transport = Hang()
    gov = governor(engine, ApiTime(api))

    async def go():
        task = asyncio.create_task(provider(api, gov).complete(make_request(tier=Tier.SCORE)))
        await asyncio.sleep(1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert used(engine, LITE) == 1 and gov.remaining_today(LITE) == 449


# --------------------------------------------------------------------------- what the day is enough for


def test_the_day_of_a_free_key_is_enough_for_about_64_jobs_and_14_better_cvs(engine):
    gov = governor(engine, Time())
    daily = DailyCalls(gov, FakeSettings({"provider": "gemini"}))
    assert daily.plan() == DailyPlan(jobs=64, better_cvs=14) and daily.remaining() == 900  # both small models
    pass_one(gov, LITE)
    assert daily.remaining() == 899
    assert DailyCalls(gov, FakeSettings({"provider": "anthropic"})).remaining() is None


def test_a_typing_mistake_in_the_limits_is_loud_and_does_not_stop_the_worker(caplog):
    assert limits_from_env({"JHP_GEMINI_LIMITS": "gemini-3.8-flash=10"}) == limits_from(None)
    assert "JHP_GEMINI_LIMITS" in caplog.text and limits_from_env({}) == limits_from(None)
