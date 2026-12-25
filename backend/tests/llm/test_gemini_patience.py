"""Gemini 503 "high demand" passes with time: long waits, few requests at once, the fallback model only at the end."""
import asyncio
import logging

import httpx
import pytest
from contracts.models import DEFAULT_MODELS, Tier
from contracts.ports import LLMError

from jhp.cv.prompts import parse_request
from jhp.llm import factory, pacing
from jhp.llm.budget import CALLS_PER_REQUEST, estimate_call
from jhp.llm.catalog import load_catalog, model_for_tier
from jhp.llm.prompts import SPECS
from jhp.worker.loop import TASK_TIMEOUT_S
from tests.llm.fake_gemini import BUSY, FACTS, FLASH, LITE, SPARE, FakeGemini, answer
from tests.llm.helpers import GOOD_TRIAGE, FakeSecrets, RecordingEgress, json_response, make_request

GOOD = (11, answer(GOOD_TRIAGE))


def heavy(**over):
    """A request for the larger model with the triage schema."""
    return make_request(tier=Tier.TAILOR, **over)


def waits(api):
    return [s for s in api.sleeps if s > pacing.GEMINI_MIN_SPACING_S]


def models(api):
    return [m for m, _ in api.calls]


def one_send(req, model=FLASH):
    return estimate_call(req, model, "gemini").usd / CALLS_PER_REQUEST


def test_the_small_model_does_the_volume_and_the_scarce_one_writes_cvs_and_drafts():
    assert {model_for_tier(t, dict(DEFAULT_MODELS), False, "gemini") for t in Tier} == {LITE}
    better = {name: load_catalog().better_model("gemini", name, spec.tier, LITE) for name, spec in SPECS.items()}
    assert {name for name, choice in better.items() if choice} == {"tailor", "answers", "cover", "outreach"}
    assert better["tailor"] == (FLASH, 4) and better["answers"] == (FLASH, 12)
    assert load_catalog().better_model("gemini", "tailor", Tier.TAILOR, SPARE) is None  # the user chose a model
    assert load_catalog().better_model("anthropic", "tailor", Tier.TAILOR, "claude-sonnet-5-5") is None
    assert load_catalog().fallback_models("gemini") == (LITE, SPARE) and load_catalog().fallback_models("anthropic") == ()


def test_a_busy_model_is_waited_for_and_then_answers_itself(caplog):
    api = FakeGemini(flash=[BUSY, BUSY, BUSY, GOOD])
    with caplog.at_level(logging.WARNING, logger="jhp.llm"):
        assert api.complete(heavy()).model == FLASH
    assert waits(api) == [5.0, 15.0, 45.0] and models(api) == [FLASH] * 4
    assert "attempt=2 of 5 wait_s=5.0 code=overloaded" in caplog.text and "llm fallback" not in caplog.text


@pytest.mark.parametrize(("roll", "wait"), [(0.0, 3.75), (1.0, 6.25)])
def test_waits_vary_by_a_quarter(roll, wait):
    api = FakeGemini(flash=[BUSY, GOOD], roll=roll)
    api.complete(heavy())
    assert waits(api) == [wait]


def test_the_fallback_answers_only_after_all_the_patience_is_used(caplog):
    api = FakeGemini(flash=[BUSY], lite=[GOOD])
    with caplog.at_level(logging.WARNING, logger="jhp.llm"):
        assert api.complete(heavy()).model == LITE
    assert models(api) == [FLASH] * 5 + [LITE] and len(waits(api)) == 4
    assert 150 <= api.now < 270 and f"llm fallback provider=gemini prompt=triage from={FLASH} to={LITE}" in caplog.text


@pytest.mark.parametrize("flash", [["deadline"], [BUSY], [BUSY, "deadline"]])
def test_no_call_outlives_its_time_whatever_the_api_does(flash):
    api = FakeGemini(flash=flash, lite=["deadline"], spare=["deadline"])
    with pytest.raises(LLMError) as err:
        api.complete(heavy())
    assert err.value.code == "overloaded" and api.now <= 260 < 270 < TASK_TIMEOUT_S
    assert max(limit for _, limit in api.calls) <= 60 and models(api)[-1] == SPARE


def test_a_call_a_user_waits_for_is_shorter():
    api = FakeGemini(lite=["deadline"])
    with pytest.raises(LLMError):
        api.complete(parse_request("Python"))
    assert api.now <= 150 and len(api.calls) >= 2


def test_a_cv_request_that_hangs_is_sent_again_to_the_same_model_within_a_minute():
    api = FakeGemini(lite=["deadline", (7, answer(FACTS))])
    assert api.complete(parse_request("Python")).model == LITE and models(api) == [LITE, LITE]
    assert api.calls[0][1] == 50 and api.now < 60


def test_the_cv_is_read_by_the_second_small_model_when_the_first_one_hangs():
    api = FakeGemini(lite=["deadline"], spare=[(7, answer(FACTS))])
    assert api.complete(parse_request("Python")).model == SPARE and api.now < 100


def test_a_limit_that_leaves_no_time_moves_on_to_the_next_model():
    limited = json_response({"error": {"code": 429, "message": "quota"}}, 429, {"Retry-After": "9999"}, lib=httpx)
    api = FakeGemini(lite=[(1, limited)], spare=[(7, answer(FACTS))])
    assert api.complete(parse_request("Python")).model == SPARE and models(api) == [LITE, SPARE]


def test_a_task_can_shorten_its_calls():
    api = FakeGemini(flash=[BUSY], lite=[BUSY])
    with pacing.limit_call_time(60), pytest.raises(LLMError):
        api.complete(heavy())
    assert api.now <= 60 and pacing.call_time_limit.get() is None


@pytest.mark.parametrize(("asked", "waited"), [("40", [40.0]), ("300", [120.0])])
def test_retry_after_is_honoured_up_to_two_minutes(asked, waited):
    busy = json_response({"error": {"code": 503, "message": "busy"}}, 503, {"Retry-After": asked}, lib=httpx)
    api = FakeGemini(flash=[(1, busy), GOOD])
    assert api.complete(heavy()).model == FLASH and waits(api) == waited


def test_the_retry_delay_in_a_429_body_is_honoured():
    details = [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "33.5s"}]
    limited = json_response({"error": {"code": 429, "message": "quota", "details": details}}, 429, lib=httpx)
    api = FakeGemini(flash=[(1, limited), GOOD])
    assert api.complete(heavy()).model == FLASH and waits(api) == [33.5]


# --------------------------------------------------------------------------- what lost requests cost


def test_requests_the_server_gave_up_on_are_booked_once_per_call():
    req = heavy()
    api = FakeGemini(flash=["deadline", "deadline", GOOD])
    answer_cost = (2000 * 1.50 + 2000 * 7.50) / 1e6
    assert api.complete(req).est_cost_usd == pytest.approx(one_send(req) + answer_cost, rel=1e-3)


def test_a_busy_answer_costs_nothing():
    api = FakeGemini(flash=[BUSY, GOOD])
    assert api.complete(heavy()).est_cost_usd == pytest.approx((2000 * 1.50 + 2000 * 7.50) / 1e6)


def test_one_silent_request_is_repeated_and_booked_and_a_second_one_ends_the_call():
    req = heavy()
    api = FakeGemini(flash=[(1, httpx.ReadTimeout("silent")), GOOD])
    assert api.complete(req).est_cost_usd > one_send(req)
    api = FakeGemini(flash=[(1, httpx.ReadTimeout("silent"))])
    with pytest.raises(LLMError) as err:
        api.complete(req)
    # the spender books the second one itself (code timeout), so both together equal what was reserved
    assert err.value.code == "timeout" and len(api.calls) == 2
    assert load_catalog().estimate_cost(FLASH, "gemini", err.value.spent) == pytest.approx(one_send(req), rel=1e-3)


def test_a_repair_after_a_lost_request_stays_within_the_reservation():
    req = heavy()
    bad = (1, answer({"facts": []}))
    api = FakeGemini(flash=["deadline", bad], lite=[GOOD])
    result = api.complete(req)
    assert models(api) == [FLASH, FLASH, LITE] and result.est_cost_usd <= 2 * one_send(req)


def test_a_repair_is_never_left_out_because_a_request_was_lost(caplog):
    """Seen with the real API: a 504, then an answer that broke a limit. Without a repair the job would have been blamed."""
    api = FakeGemini(lite=["deadline", (1, answer({"facts": []})), GOOD])
    result = api.complete(make_request(tier=Tier.SCORE))
    assert result.model == LITE and models(api) == [LITE] * 3
    assert result.est_cost_usd < 3 * one_send(make_request(tier=Tier.SCORE), LITE)
    assert "llm answer invalid provider=gemini prompt=triage" in caplog.text and "missing" in caplog.text


# --------------------------------------------------------------------------- pacing


def test_ten_simultaneous_calls_start_two_at_a_time_and_a_second_apart():
    async def scenario():
        now, running, peak, starts = [0.0], [0], [0], []
        wake: list[tuple[float, asyncio.Future]] = []

        async def sleep(seconds):
            future = asyncio.get_running_loop().create_future()
            wake.append((now[0] + seconds, future))
            await future

        pacer = pacing.Pacer(2, 1.0, clock=lambda: now[0], sleep=sleep)

        async def one():
            async with pacer.slot():
                starts.append(now[0])
                running[0] += 1
                peak[0] = max(peak[0], running[0])
                await sleep(0.3)
                running[0] -= 1

        tasks = [asyncio.create_task(one()) for _ in range(10)]
        while not all(t.done() for t in tasks):
            for _ in range(5):
                await asyncio.sleep(0)
            if wake:
                wake.sort(key=lambda w: w[0])
                at, future = wake.pop(0)
                now[0] = at
                future.set_result(None)
        return peak[0], starts

    peak, starts = asyncio.run(scenario())
    assert peak <= 2 and len(starts) == 10
    assert min(b - a for a, b in zip(starts, starts[1:], strict=False)) >= 1.0


def test_all_gemini_providers_of_the_process_share_one_pacer():
    one, two = (factory.build_provider("gemini", {t: LITE for t in Tier}, secrets=FakeSecrets(), egress=RecordingEgress()) for _ in range(2))
    assert one._pacer is two._pacer is pacing.shared_pacer("gemini")
    assert pacing.shared_pacer("anthropic") is None
