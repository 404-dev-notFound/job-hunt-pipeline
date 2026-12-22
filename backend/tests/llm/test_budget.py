import asyncio

import pytest
from contracts.models import Caps, Tier
from contracts.ports import LLMError, TestResult

from jhp.llm.budget import CALLS_PER_REQUEST, BudgetGuard, estimate_call
from jhp.llm.catalog import load_catalog
from jhp.llm.keytest import TestAiKeyPayload, run_key_test
from jhp.llm.ledger import UsageLedger
from jhp.pipeline.context import current_run_id, current_run_step_id
from tests.llm.helpers import FakeProvider, FakeSecrets, FakeSettings, FixedClock, make_request, triage_result, usage_rows
from tests.llm.test_keytest import OK, ScriptedProvider
from tests.llm.test_router import Harness


class SlowProvider(FakeProvider):
    async def complete(self, req):
        await asyncio.sleep(0.01)
        return await super().complete(req)


def one_call_estimate(**over):
    req = make_request(**over)
    return estimate_call(req, "claude-haiku-5-5", "anthropic")


def test_estimate_covers_the_repair_call():
    single = load_catalog().estimate_cost("claude-haiku-5-5", "anthropic",
                                          __import__("jhp.llm.catalog", fromlist=["Usage"]).Usage(
                                              input_tokens=one_call_estimate().tokens_in // CALLS_PER_REQUEST,
                                              output_tokens=one_call_estimate().tokens_out // CALLS_PER_REQUEST))
    assert one_call_estimate().usd == pytest.approx(single * CALLS_PER_REQUEST) and CALLS_PER_REQUEST == 2


def test_cap_between_one_and_two_calls_blocks_the_call(engine):
    est = one_call_estimate().usd
    h = Harness(engine, FakeProvider(triage_result()), ai={"caps": {"usd_per_run": est * 0.75, "usd_per_day": 100, "usd_per_month": 100}})
    with pytest.raises(LLMError) as err:
        h.call()
    assert err.value.code == "budget_stopped" and h.provider.requests == []


def test_concurrent_calls_cannot_overshoot_the_run_cap(engine):
    est = one_call_estimate()
    caps = {"usd_per_run": est.usd * 2.5, "usd_per_day": 100, "usd_per_month": 100,
            "tokens_per_run": 10**9, "tokens_per_day": 10**9}
    h = Harness(engine, SlowProvider(triage_result(cost=est.usd / 2)), ai={"caps": caps})

    async def burst():
        calls = [h.router.complete(make_request(untrusted_text=f"posting {i}")) for i in range(10)]
        return await asyncio.gather(*calls, return_exceptions=True)

    outcomes = asyncio.run(burst())
    succeeded = [o for o in outcomes if not isinstance(o, Exception)]
    stopped = [o for o in outcomes if isinstance(o, LLMError) and o.code == "budget_stopped"]
    assert len(succeeded) == 2 and len(stopped) == 8
    assert sum(r["est_cost_usd"] for r in usage_rows(engine)) <= est.usd * 2.5


def test_concurrent_calls_cannot_overshoot_the_day_cap_either(engine):
    est = one_call_estimate()
    caps = {"usd_per_run": 100, "usd_per_day": est.usd * 3.5, "usd_per_month": 100, "tokens_per_run": 10**9, "tokens_per_day": 10**9}
    h = Harness(engine, SlowProvider(triage_result(cost=est.usd / 2)), ai={"caps": caps})

    async def burst():
        return await asyncio.gather(*[h.router.complete(make_request(untrusted_text=f"p{i}")) for i in range(10)],
                                    return_exceptions=True)

    assert sum(not isinstance(o, Exception) for o in asyncio.run(burst())) == 3


def test_reservation_is_released_when_the_provider_fails(engine):
    from jhp.llm.errors import ProviderError

    est = one_call_estimate()
    caps = {"usd_per_run": est.usd * 1.2, "usd_per_day": 100, "usd_per_month": 100}
    h = Harness(engine, FakeProvider(ProviderError("rate_limited"), triage_result(cost=0.0001)), ai={"caps": caps})
    with pytest.raises(LLMError):
        h.call(untrusted_text="a")
    h.call(untrusted_text="b")  # would be budget_stopped if the failed call's reservation had leaked


def test_run_totals_are_kept_per_run_id(engine):
    est = one_call_estimate()
    caps = {"usd_per_run": est.usd * 1.5, "usd_per_day": 100, "usd_per_month": 100}
    h = Harness(engine, FakeProvider(triage_result(cost=est.usd)), ai={"caps": caps})
    token = current_run_id.set(1)
    try:
        h.call(untrusted_text="a")
        with pytest.raises(LLMError):
            h.call(untrusted_text="b")
        current_run_id.set(2)
        h.call(untrusted_text="c")
    finally:
        current_run_id.reset(token)


def test_ledger_rows_take_the_ambient_run_step(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    token = current_run_step_id.set(99)
    try:
        h.call(run_step_id=None)
        h.call(run_step_id=5, untrusted_text="other")
    finally:
        current_run_step_id.reset(token)
    assert [r["run_step_id"] for r in usage_rows(engine)] == [99, 5]


def test_key_test_calls_are_capped_and_ledgered(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    provider = ScriptedProvider(OK)
    outcome = asyncio.run(run_key_test(TestAiKeyPayload(), factory=lambda p, m: provider, secrets=FakeSecrets(),
                                       settings=h.settings, clock=h.clock, spender=h.router.spender))
    rows = usage_rows(engine)
    assert outcome.gate.passed == 3 and len(rows) == 4  # the probe plus three gate calls
    assert {r["tier"] for r in rows} == {"triage"}


def test_key_test_gate_stops_at_the_cap_without_calling_the_provider(engine):
    h = Harness(engine, FakeProvider(triage_result()), ai={"caps": {"usd_per_day": 0.0, "usd_per_run": 0.0, "usd_per_month": 0.0}})
    provider = ScriptedProvider(OK)
    outcome = asyncio.run(run_key_test(TestAiKeyPayload(), factory=lambda p, m: provider, secrets=FakeSecrets(),
                                       settings=h.settings, clock=h.clock, spender=h.router.spender))
    assert outcome.gate.passed == 0 and provider.calls == 0
    assert h.settings.settings.ai.models[Tier.TRIAGE] == "claude-haiku-5-5"  # a cap is not a model failure


def test_failed_connection_is_not_ledgered(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    provider = ScriptedProvider(TestResult(ok=False, status="invalid_key", models=[]))
    asyncio.run(run_key_test(TestAiKeyPayload(), factory=lambda p, m: provider, secrets=FakeSecrets(),
                             settings=h.settings, clock=h.clock, spender=h.router.spender))
    assert usage_rows(engine) == []


def test_guard_with_default_caps_object():
    ledger_guard = BudgetGuard(UsageLedger.__new__(UsageLedger))  # constructed only, never queried
    assert ledger_guard.run_totals == (0.0, 0) and Caps().usd_per_run == 1.0
