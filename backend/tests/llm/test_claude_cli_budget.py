"""Claude CLI provider through the router: calls are counted per day (no dollars), tokens count, the bridge's
notional cost is never booked, and the key test uses no quota."""
import asyncio

import httpx
import pytest
from contracts.models import Tier
from contracts.ports import LLMError, TestResult

import jhp.llm.spend as spend
from jhp.llm.breaker import SECRET_FOR_PROVIDER
from jhp.llm.catalog import model_for_tier
from jhp.llm.keytest import TestAiKeyPayload, run_key_test
from jhp.llm.providers.claude_cli import ClaudeCliProvider
from tests.llm.helpers import (
    GOOD_TRIAGE, FakeProvider, FakeSecrets, FakeSettings, FixedClock, Recorder, json_response, make_request, no_sleep,
    triage_result, usage_rows,
)
from tests.llm.test_router import Harness


MODELS_CLI = {Tier.TRIAGE: "haiku", Tier.SCORE: "sonnet", Tier.TAILOR: "sonnet"}


def cli_harness(engine, provider):
    return Harness(engine, provider, ai={"provider": "claude_cli"}, secrets=FakeSecrets({"claude_bridge_token": "x" * 12}))


def test_defaults_are_the_tier_aliases_and_nothing_is_priced():
    models = {tier: model_for_tier(tier, {}, False, "claude_cli") for tier in Tier}
    assert models == {Tier.TRIAGE: "haiku", Tier.SCORE: "sonnet", Tier.TAILOR: "sonnet"}


def test_the_router_builds_the_cli_provider_and_books_tokens_but_zero_dollars(engine):
    h = cli_harness(engine, FakeProvider(triage_result(cost=0.0, tokens_in=700, tokens_out=70, model="haiku")))
    h.call()
    assert h.factory_calls[0][0] == "claude_cli"
    rows = usage_rows(engine)
    assert len(rows) == 1 and rows[0]["provider"] == "claude_cli" and rows[0]["est_cost_usd"] == 0.0
    assert (rows[0]["tokens_in"], rows[0]["tokens_out"]) == (700, 70)


def test_a_tiny_dollar_cap_does_not_stop_calls_that_cost_nothing(engine):
    h = Harness(engine, FakeProvider(triage_result(cost=0.0, model="haiku")),
                ai={"provider": "claude_cli", "caps": {"usd_per_run": 0.0, "usd_per_day": 0.0, "usd_per_month": 0.0}})
    h.call()
    h.call(untrusted_text="another posting")


def real_cli_harness(engine, rec, **ai):
    """The real adapter behind the router, a recorded bridge underneath: attempts are counted by the real gate."""
    h = Harness(engine, None, ai={"provider": "claude_cli", **ai}, secrets=FakeSecrets({"claude_bridge_token": "x" * 12}))
    h.provider = ClaudeCliProvider(models=MODELS_CLI, secrets=h.secrets, base_url="http://127.0.0.1:47821",
                                   transport=rec.transport, sleep=no_sleep)
    return h


def attempts(engine):
    return [r for r in usage_rows(engine) if r["model"].endswith(":attempt")]


def bridge_ok():
    return json_response({"ok": True, "structured": GOOD_TRIAGE, "usage": {"input_tokens": 1, "output_tokens": 5}}, lib=httpx)


def bridge_fail(kind, status):
    return json_response({"ok": False, "error_kind": kind, "message": "x"}, status, lib=httpx)


def test_daily_call_cap_stops_further_calls_before_anything_is_sent(engine, monkeypatch):
    monkeypatch.setattr(spend, "CALL_CAPPED_PROVIDERS", {"claude_cli": 2})
    rec = Recorder(bridge_ok(), lib=httpx)
    h = real_cli_harness(engine, rec)
    h.call(untrusted_text="one")
    h.call(untrusted_text="two")
    with pytest.raises(LLMError) as err:
        h.call(untrusted_text="three")
    assert err.value.code == "budget_stopped" and "call cap" in str(err.value)
    assert len(rec.requests) == 2 and len(attempts(engine)) == 2


@pytest.mark.parametrize(("kind", "status"), [("timeout", 504), ("bad_output", 502), ("bridge_error", 502),
                                              ("rate_limited", 429), ("not_logged_in", 502), ("busy", 503)])
def test_failed_calls_are_counted_and_never_retried(engine, kind, status):
    rec = Recorder(bridge_fail(kind, status), lib=httpx)
    h = real_cli_harness(engine, rec)
    with pytest.raises(LLMError):
        h.call()
    assert len(rec.requests) == 1, "one app call must start at most one claude run"
    assert len(attempts(engine)) == 1


def test_an_app_side_timeout_counts_once_starts_one_process_and_is_not_retried(engine):
    class Slow(httpx.AsyncBaseTransport):
        calls = 0

        async def handle_async_request(self, request):
            Slow.calls += 1
            await asyncio.sleep(5)

    h = Harness(engine, None, ai={"provider": "claude_cli"}, secrets=FakeSecrets({"claude_bridge_token": "x" * 12}))
    h.provider = ClaudeCliProvider(models=MODELS_CLI, secrets=h.secrets, base_url="http://127.0.0.1:47821",
                                   transport=Slow(), sleep=no_sleep)
    with pytest.raises(LLMError) as err:
        h.call(timeout_s=1)
    assert err.value.code == "timeout" and Slow.calls == 1 and len(attempts(engine)) == 1
    # The attempt row is the only booking: the cost estimate other providers get for a timeout would count it twice.
    (row,) = usage_rows(engine)
    assert (row["tokens_in"] or 0, row["tokens_out"] or 0, row["est_cost_usd"] or 0) == (0, 0, 0)


def test_the_repair_call_is_an_attempt_too_and_the_cap_is_checked_before_each_attempt(engine, monkeypatch):
    monkeypatch.setattr(spend, "CALL_CAPPED_PROVIDERS", {"claude_cli": 1})
    bad = json_response({"ok": True, "structured": {"archetype_fit": "nope"}, "usage": {}}, lib=httpx)
    rec = Recorder(bad, lib=httpx)
    h = real_cli_harness(engine, rec)
    with pytest.raises(LLMError) as err:
        h.call()
    assert err.value.code == "budget_stopped", "the repair attempt would be the 2nd call of a 1-call cap"
    assert len(rec.requests) == 1 and len(attempts(engine)) == 1


def test_repair_attempt_is_counted_when_the_cap_allows_it(engine):
    bad = json_response({"ok": True, "structured": {"archetype_fit": "nope"}, "usage": {}}, lib=httpx)
    rec = Recorder(bad, bridge_ok(), lib=httpx)
    h = real_cli_harness(engine, rec)
    h.call()
    assert len(rec.requests) == 2 and len(attempts(engine)) == 2


def test_the_cap_is_not_bypassed_by_token_less_failures(engine, monkeypatch):
    monkeypatch.setattr(spend, "CALL_CAPPED_PROVIDERS", {"claude_cli": 3})
    rec = Recorder(bridge_fail("timeout", 504), lib=httpx)
    h = real_cli_harness(engine, rec)
    for _ in range(3):
        with pytest.raises(LLMError):
            h.call()
    with pytest.raises(LLMError) as err:
        h.call()
    assert err.value.code == "budget_stopped" and len(rec.requests) == 3


def test_a_new_day_resets_the_attempt_count(engine, monkeypatch):
    monkeypatch.setattr(spend, "CALL_CAPPED_PROVIDERS", {"claude_cli": 1})
    rec = Recorder(bridge_ok(), lib=httpx)
    h = real_cli_harness(engine, rec)
    h.call(untrusted_text="one")
    h.clock.current = h.clock.current.replace(day=h.clock.current.day + 1)
    h.call(untrusted_text="two")


def test_the_provider_refuses_to_run_outside_the_spend_gate(engine):
    rec = Recorder(bridge_ok(), lib=httpx)
    provider = ClaudeCliProvider(models=MODELS_CLI, secrets=FakeSecrets({"claude_bridge_token": "x" * 12}),
                                 base_url="http://127.0.0.1:47821", transport=rec.transport, sleep=no_sleep)
    with pytest.raises(LLMError) as err:
        asyncio.run(provider.complete(make_request()))
    assert err.value.code == "budget_stopped" and rec.requests == []


def test_call_cap_does_not_apply_to_other_providers(engine, monkeypatch):
    monkeypatch.setattr(spend, "CALL_CAPPED_PROVIDERS", {"claude_cli": 1})
    h = Harness(engine, FakeProvider(triage_result()))
    for i in range(3):
        h.call(untrusted_text=f"posting {i}")


def test_the_breaker_stores_the_status_under_the_bridge_token_name():
    assert SECRET_FOR_PROVIDER["claude_cli"] == "claude_bridge_token"


class StatusOnly:
    id = "claude_cli"

    def __init__(self, result):
        self.result = result
        self.completions = 0

    async def test_connection(self):
        return self.result

    async def complete(self, req):
        self.completions += 1
        raise AssertionError("the key test must not call the model for claude_cli")


def test_key_test_is_a_status_check_only_no_gate_calls_and_no_ledger_row(engine):
    from jhp.llm.budget import BudgetGuard
    from jhp.llm.ledger import UsageLedger
    from jhp.llm.spend import Spender

    ledger = UsageLedger(engine, FixedClock())
    provider = StatusOnly(TestResult(ok=True, status="ok", models=["haiku", "sonnet", "sonnet"]))
    secrets, settings = FakeSecrets({"claude_bridge_token": "x" * 12}), FakeSettings({"provider": "claude_cli"})
    outcome = asyncio.run(run_key_test(TestAiKeyPayload.model_validate({}), factory=lambda pid, models: provider, secrets=secrets,
                                       settings=settings, clock=FixedClock(), spender=Spender(ledger, BudgetGuard(ledger))))
    assert outcome.ok and outcome.gate is None and provider.completions == 0
    assert secrets.statuses == [("claude_bridge_token", "ok", None)]
    assert settings.settings.ai.status == "ok" and usage_rows(engine) == []
