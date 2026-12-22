import asyncio
import logging

import pytest
from contracts.models import Tier
from contracts.ports import LLMError
from sqlalchemy import select

from contracts import tables
from jhp.llm.breaker import CircuitBreaker
from jhp.llm.budget import BudgetGuard
from jhp.llm.errors import ProviderError
from jhp.llm.ledger import CacheStore, SqlEgressLog, UsageLedger
from jhp.llm.catalog import Usage
from jhp.llm.router import Router
from tests.llm.helpers import (
    CANARY_KEY, FakeProvider, FakeSecrets, FakeSettings, FixedClock, make_request, triage_result, usage_rows,
)


def run(coro):
    return asyncio.run(coro)


class Harness:
    def __init__(self, engine, provider, ai=None, secrets=None):
        self.clock = FixedClock()
        self.settings = FakeSettings(ai)
        self.provider = provider
        self.factory_calls: list[tuple[str, dict]] = []
        self.ledger = UsageLedger(engine, self.clock)
        self.secrets = secrets or FakeSecrets({"ai:anthropic": CANARY_KEY})
        self.router = Router(settings=self.settings, factory=self._factory, ledger=self.ledger,
                             cache=CacheStore(engine, self.clock), guard=BudgetGuard(self.ledger),
                             breaker=CircuitBreaker(self.settings, self.clock, self.secrets), clock=self.clock)

    def _factory(self, provider_id, models):
        self.factory_calls.append((provider_id, models))
        return self.provider

    def call(self, **over):
        return run(self.router.complete(make_request(**over)))


def test_tier_to_model(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    h.call()
    provider_id, models = h.factory_calls[0]
    assert provider_id == "anthropic"
    assert models == {Tier.TRIAGE: "claude-haiku-5-5", Tier.SCORE: "claude-sonnet-5-5", Tier.TAILOR: "claude-sonnet-5-5"}


def test_opus_toggle_swaps_tailor_only(engine):
    h = Harness(engine, FakeProvider(triage_result()), ai={"quality_opus": True})
    h.call()
    models = h.factory_calls[0][1]
    assert models[Tier.TAILOR] == "claude-opus-5-5" and models[Tier.SCORE] == "claude-sonnet-5-5"


def test_ollama_refused_for_tailor_without_calling_the_provider(engine):
    h = Harness(engine, FakeProvider(triage_result()), ai={"provider": "ollama"})
    with pytest.raises(LLMError) as err:
        h.call(tier=Tier.TAILOR)
    assert err.value.code == "bad_output" and h.factory_calls == []


def test_ollama_triage_uses_provider_default_model(engine):
    h = Harness(engine, FakeProvider(triage_result(cost=0.0)), ai={"provider": "ollama"})
    h.call()
    assert h.factory_calls[0][0] == "ollama" and h.factory_calls[0][1][Tier.TRIAGE] == "llama3.1:8b"


def test_cache_hit_skips_provider_and_spend(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    first, second = h.call(), h.call()
    assert first.parsed == second.parsed and second.est_cost_usd == 0.0
    assert len(h.provider.requests) == 1 and len(usage_rows(engine)) == 1
    assert (h.router.stats.cache_hits, h.router.stats.cache_misses) == (1, 1)


@pytest.mark.parametrize("change", [{"prompt_version": "triage-v2"}, {"untrusted_text": "Another posting"},
                                    {"system": "You triage postings differently."}])
def test_cache_misses_when_inputs_or_prompt_version_change(engine, change):
    h = Harness(engine, FakeProvider(triage_result()))
    h.call()
    h.call(**change)
    assert len(h.provider.requests) == 2


def test_cache_misses_when_the_tier_or_token_cap_changes_even_on_the_same_model(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    h.call()
    h.call(tier=Tier.SCORE, prompt_name="triage")  # same output model, different tier (effort) on another model
    h.call(max_output_tokens=900)
    assert len(h.provider.requests) == 3


def test_cache_misses_when_the_model_changes(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    h.call()
    h.settings.settings = h.settings.settings.model_copy(update={"ai": h.settings.settings.ai.model_copy(
        update={"models": {Tier.TRIAGE: "claude-sonnet-5-5", Tier.SCORE: "claude-sonnet-5-5", Tier.TAILOR: "claude-sonnet-5-5"}})})
    h.call()
    assert len(h.provider.requests) == 2


def test_expired_cache_entry_is_a_miss(engine):
    from datetime import timedelta

    h = Harness(engine, FakeProvider(triage_result()))
    h.call()
    h.clock.current += timedelta(days=31)
    h.call()
    assert len(h.provider.requests) == 2


def test_cached_entry_that_no_longer_validates_is_a_miss(engine):
    h = Harness(engine, FakeProvider(triage_result()))
    h.call()
    with engine.begin() as conn:
        conn.execute(tables.llm_cache.update().values(response='{"parsed": {"bogus": 1}, "model": "x"}'))
    h.call()
    assert len(h.provider.requests) == 2


def test_precall_estimate_blocks_before_any_provider_call(engine):
    h = Harness(engine, FakeProvider(triage_result()), ai={"caps": {"usd_per_run": 0.000001}})
    with pytest.raises(LLMError) as err:
        h.call()
    assert err.value.code == "budget_stopped" and h.factory_calls == []


def test_month_cap_stops_the_run(engine):
    h = Harness(engine, FakeProvider(triage_result(cost=0.4)), ai={"caps": {"usd_per_month": 0.5, "usd_per_run": 5, "usd_per_day": 5}})
    h.call(untrusted_text="a")
    with pytest.raises(LLMError) as err:
        h.call(untrusted_text="b")
        h.call(untrusted_text="c")
    assert err.value.code == "budget_stopped" and "monthly" in str(err.value)


def test_day_cap_survives_a_new_router_but_run_cap_resets(engine):
    caps = {"usd_per_day": 0.01, "usd_per_run": 0.01, "usd_per_month": 100}
    first = Harness(engine, FakeProvider(triage_result(cost=0.0099)), ai={"caps": caps})
    first.call(untrusted_text="a")
    again = Harness(engine, FakeProvider(triage_result(cost=0.0099)), ai={"caps": caps})
    with pytest.raises(LLMError) as err:
        again.call(untrusted_text="b")
    assert "daily" in str(err.value)


def test_runaway_loop_is_stopped_by_the_run_token_cap(engine):
    h = Harness(engine, FakeProvider(triage_result(tokens_in=4000, tokens_out=1000)),
                ai={"caps": {"tokens_per_run": 20_000, "tokens_per_day": 10**9, "usd_per_run": 100, "usd_per_day": 100, "usd_per_month": 100}})
    done = 0
    with pytest.raises(LLMError) as err:
        for i in range(1000):
            h.call(untrusted_text=f"posting {i}")
            done += 1
    assert err.value.code == "budget_stopped" and 1 <= done < 10


def test_reset_run_restores_the_run_budget(engine):
    h = Harness(engine, FakeProvider(triage_result(tokens_in=4000, tokens_out=1000)),
                ai={"caps": {"tokens_per_run": 6_000, "tokens_per_day": 10**9, "usd_per_run": 100, "usd_per_day": 100, "usd_per_month": 100}})
    h.call(untrusted_text="a")
    with pytest.raises(LLMError):
        h.call(untrusted_text="b")
    h.router.reset_run()
    h.call(untrusted_text="c")


def test_usage_ledger_rows_hold_counts_only(engine):
    h = Harness(engine, FakeProvider(triage_result(cost=0.002)))
    h.call(run_step_id=42)
    row = usage_rows(engine)[0]
    assert row["run_step_id"] == 42 and row["tier"] == "triage" and row["provider"] == "anthropic"
    assert row["est_cost_usd"] == 0.002 and row["tokens_in"] == 1000
    assert set(row) == {"ts", "run_step_id", "provider", "model", "tier", "tokens_in", "tokens_out", "tokens_cached", "est_cost_usd"}
    assert "Senior ML engineer" not in str(row) and CANARY_KEY not in str(row)


def test_failed_repair_spend_is_still_ledgered(engine):
    err = ProviderError("bad_output", spent=Usage(input_tokens=500, output_tokens=60), model="claude-haiku-5-5")
    h = Harness(engine, FakeProvider(err))
    with pytest.raises(LLMError):
        h.call()
    rows = usage_rows(engine)
    assert len(rows) == 1 and rows[0]["tokens_in"] == 500 and rows[0]["est_cost_usd"] > 0


def test_three_auth_errors_pause_and_block_further_calls(engine):
    h = Harness(engine, FakeProvider(ProviderError("invalid_key")))
    for i in range(3):
        with pytest.raises(LLMError):
            h.call(untrusted_text=f"p{i}")
    assert h.settings.updates == [("ai", {"status": "invalid_key"})]
    assert h.secrets.statuses[-1][:2] == ("ai:anthropic", "invalid_key")
    calls = len(h.provider.requests)
    with pytest.raises(LLMError) as err:
        h.call(untrusted_text="after")
    assert err.value.code == "invalid_key" and len(h.provider.requests) == calls


def test_credit_errors_trip_with_no_credit_status(engine):
    h = Harness(engine, FakeProvider(ProviderError("no_credit")))
    for i in range(3):
        with pytest.raises(LLMError):
            h.call(untrusted_text=f"p{i}")
    assert h.settings.settings.ai.status == "no_credit"


def test_success_or_transient_errors_do_not_trip_the_breaker(engine):
    script = [ProviderError("invalid_key"), ProviderError("invalid_key"), triage_result(),
              ProviderError("invalid_key"), ProviderError("rate_limited"), ProviderError("invalid_key")]
    h = Harness(engine, FakeProvider(*script))
    for i in range(len(script)):
        try:
            h.call(untrusted_text=f"p{i}")
        except LLMError:
            pass
    assert h.settings.updates == []


def test_paused_state_is_cleared_by_a_successful_key_test(engine):
    h = Harness(engine, FakeProvider(triage_result()), ai={"status": "invalid_key"})
    with pytest.raises(LLMError):
        h.call()
    h.settings.update_section("ai", {"status": "ok"})
    h.call()


def test_no_prompt_or_key_in_logs(engine, caplog):
    h = Harness(engine, FakeProvider(ProviderError("rate_limited"), triage_result()))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(LLMError):
            h.call()
        h.call()
    assert "Senior ML engineer" not in caplog.text and CANARY_KEY not in caplog.text
    assert "Rubric and confirmed profile" not in caplog.text


def test_egress_log_rows_have_host_only(engine):
    SqlEgressLog(engine, FixedClock()).record("api.anthropic.com", "ai", "ok", 120)
    with engine.connect() as conn:
        row = conn.execute(select(tables.network_log)).one()
    assert (row.component, row.host, row.purpose, row.bytes) == ("worker", "api.anthropic.com", "ai", 120)
