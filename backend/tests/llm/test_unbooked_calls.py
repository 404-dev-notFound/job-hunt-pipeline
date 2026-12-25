"""A request that may have been generated is never free: a call that is cancelled in flight and a connection that drops
after the request went out are booked like a timeout, and the second is not sent again. Real router, spender, ledger and
adapters; only the HTTP transport is a fake."""
import asyncio

import httpx
import httpx2
import pytest
from contracts.models import Tier
from contracts.ports import LLMError

from jhp.llm.budget import CALLS_PER_REQUEST, estimate_call
from jhp.llm.errors import ProviderError
from jhp.llm.providers.anthropic import AnthropicProvider
from jhp.llm.providers.gemini import GeminiProvider
from jhp.llm.providers.ollama import OllamaProvider
from tests.llm.helpers import FakeProvider, FakeSecrets, Recorder, make_request, no_sleep, triage_result, usage_rows
from tests.llm.test_router import Harness

ADAPTERS = {
    "anthropic": (AnthropicProvider, httpx2, "claude-haiku-5-5"),
    "gemini": (GeminiProvider, httpx, None),
}


def harness(engine, provider_id, failure):
    cls, lib, _ = ADAPTERS[provider_id]
    recorder = Recorder(failure(lib), lib=lib)
    h = Harness(engine, None, ai={"provider": provider_id}, secrets=FakeSecrets({f"ai:{provider_id}": "k" * 30}))
    h.router._factory = lambda _p, models: cls(models=models, secrets=h.secrets, sleep=no_sleep, transport=recorder.transport)
    return h, recorder


def one_send(req, model, provider_id):
    return estimate_call(req, model, provider_id).usd / CALLS_PER_REQUEST


@pytest.mark.parametrize("provider_id", sorted(ADAPTERS))
@pytest.mark.parametrize("error", ["ReadError", "RemoteProtocolError", "WriteError"])
def test_a_connection_dropped_after_the_send_is_booked_and_not_sent_again(engine, provider_id, error):
    h, recorder = harness(engine, provider_id, lambda lib: getattr(lib, error)("dropped"))
    with pytest.raises(LLMError) as err:
        h.call()
    assert err.value.code == "network" and len(recorder.requests) == 1
    rows = usage_rows(engine)
    assert len(rows) == 1 and rows[0]["est_cost_usd"] == pytest.approx(one_send(make_request(), rows[0]["model"], provider_id))
    assert rows[0]["est_cost_usd"] > 0 and h.router.spender.guard.run_totals[0] == pytest.approx(rows[0]["est_cost_usd"])


@pytest.mark.parametrize("provider_id", sorted(ADAPTERS))
def test_a_connection_that_was_never_made_is_retried_and_costs_nothing(engine, provider_id):
    h, recorder = harness(engine, provider_id, lambda lib: lib.ConnectError("refused"))
    with pytest.raises(LLMError) as err:
        h.call()
    assert err.value.code == "network" and len(recorder.requests) == (5 if provider_id == "gemini" else 3) and usage_rows(engine) == []


def test_an_unreadable_answer_is_booked_and_not_requested_again(engine):
    h, recorder = harness(engine, "gemini", lambda lib: lib.Response(200, content=b"not json", headers={"content-type": "application/json"}))
    with pytest.raises(LLMError):
        h.call()
    assert len(recorder.requests) == 1 and len(usage_rows(engine)) == 1


@pytest.mark.parametrize(("error", "sends"), [("ReadError", 1), ("ConnectError", 3)])
def test_the_local_model_follows_the_same_rule(error, sends):
    recorder = Recorder(getattr(httpx, error)("x"), lib=httpx)
    provider = OllamaProvider(models={Tier.TRIAGE: "llama3.1:8b"}, base_url="http://localhost:11434", sleep=no_sleep,
                              transport=recorder.transport)
    with pytest.raises(ProviderError) as err:
        asyncio.run(provider.complete(make_request()))
    assert len(recorder.requests) == sends and err.value.maybe_billed is (sends == 1)


class Hanging(FakeProvider):
    async def complete(self, req):
        self.requests.append(req)
        await asyncio.sleep(3600)


def cancel_in_flight(h, **over):
    async def scenario():
        await asyncio.wait_for(h.router.complete(make_request(**over)), 0.05)  # what the 300 s task limit does

    with pytest.raises(TimeoutError):
        asyncio.run(scenario())


def test_a_call_cancelled_in_flight_is_booked_and_releases_its_reservation(engine):
    h = Harness(engine, Hanging())
    cancel_in_flight(h)
    rows = usage_rows(engine)
    assert len(h.provider.requests) == 1 and len(rows) == 1 and rows[0]["run_step_id"] == 7
    booked = estimate_call(make_request(), "claude-haiku-5-5", "anthropic").usd  # first call and repair: which one hung is unknown
    assert rows[0]["est_cost_usd"] == pytest.approx(booked) and rows[0]["tier"] == Tier.TRIAGE.value
    assert h.router.spender.guard.run_totals[0] == pytest.approx(booked)
    assert h.router.spender.guard._pending_usd == pytest.approx(0)


def test_cancelled_calls_reach_the_day_cap(engine):
    one = one_send(make_request(), "claude-haiku-5-5", "anthropic")
    h = Harness(engine, Hanging(), ai={"caps": {"usd_per_run": 100, "usd_per_day": one * 5, "usd_per_month": 100}})
    cancel_in_flight(h, untrusted_text="Senior ML engineer, Dubai, remote ok.")
    cancel_in_flight(h, untrusted_text="Senior ML engineer, Dubai, remote ok!")
    with pytest.raises(LLMError) as err:
        h.call()
    assert err.value.code == "budget_stopped" and len(h.provider.requests) == 2


def test_a_call_that_is_refused_before_it_starts_books_nothing(engine):
    h = Harness(engine, FakeProvider(triage_result()), ai={"caps": {"usd_per_run": 0, "usd_per_day": 0, "usd_per_month": 0}})
    with pytest.raises(LLMError):
        h.call()
    assert usage_rows(engine) == []


def test_a_call_capped_provider_books_no_dollar_row_when_cancelled(engine):
    h = Harness(engine, Hanging(), ai={"provider": "claude_cli"})
    cancel_in_flight(h)
    assert usage_rows(engine) == []  # its attempts are counted by the provider through the attempt gate, never twice
