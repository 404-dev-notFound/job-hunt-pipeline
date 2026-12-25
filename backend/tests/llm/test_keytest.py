import asyncio
import json

import pytest
from contracts.models import DEFAULT_MODELS, Tier
from contracts.ports import LLMError, TestResult
from pydantic import ValidationError

from jhp.llm.errors import ProviderError
from jhp.llm.keytest import GATE_POSTINGS, TestAiKeyPayload, run_key_test
from jhp.llm.pacing import call_time_limit
from jhp.llm.providers.anthropic import AnthropicProvider
from jhp.worker.handlers import ai as handler
from jhp.worker.loop import TASK_TIMEOUT_S
from tests.llm.helpers import (
    CANARY_KEY, GOOD_TRIAGE, FakeSecrets, FakeSettings, FixedClock, Recorder, anthropic_message, fixture,
    json_response, memory_spender, no_sleep, triage_result,
)


class ScriptedProvider:
    id = "scripted"

    def __init__(self, connection, completions=None):
        self.connection = connection
        self.completions = list(completions or [triage_result()])
        self.calls = 0

    async def test_connection(self):
        return self.connection

    async def complete(self, req):
        self.calls += 1
        item = self.completions.pop(0) if len(self.completions) > 1 else self.completions[0]
        if isinstance(item, LLMError):
            raise item
        return item


def run(payload, provider, secrets=None, settings=None):
    secrets = secrets or FakeSecrets({"ai:anthropic": CANARY_KEY})
    settings = settings or FakeSettings()
    outcome = asyncio.run(run_key_test(TestAiKeyPayload.model_validate(payload), factory=lambda pid, models: provider,
                                       secrets=secrets, settings=settings, clock=FixedClock(), spender=memory_spender()))
    return outcome, secrets, settings


OK = TestResult(ok=True, status="ok", models=["claude-haiku-5-5"])


def test_success_records_status_and_runs_the_three_posting_gate():
    provider = ScriptedProvider(OK)
    outcome, secrets, settings = run({}, provider)
    assert outcome.ok and outcome.gate.passed == 3 and provider.calls == 4 and outcome.gate.evaluate == "ok"
    assert secrets.statuses == [("ai:anthropic", "ok", None)]
    assert settings.settings.ai.status == "ok"
    assert settings.settings.ai.models[Tier.TRIAGE] == "claude-haiku-5-5"


def test_failed_key_is_recorded_and_no_gate_calls_are_made():
    bad = TestResult(ok=False, status="invalid_key", models=[], detail="the provider rejected the API key")
    provider = ScriptedProvider(bad)
    outcome, secrets, settings = run({}, provider)
    assert not outcome.ok and outcome.status == "invalid_key" and outcome.gate is None and provider.calls == 0
    assert secrets.statuses == [("ai:anthropic", "invalid_key", "invalid_key")]
    assert settings.settings.ai.status == "invalid_key"


def test_cheap_tier_that_fails_the_gate_falls_back_to_the_score_model():
    provider = ScriptedProvider(OK, [ProviderError("bad_output")])
    outcome, _, settings = run({}, provider)
    assert outcome.gate.passed == 0 and outcome.gate.triage_model == "claude-sonnet-5-5"
    assert settings.settings.ai.models[Tier.TRIAGE] == "claude-sonnet-5-5"
    assert settings.settings.ai.models[Tier.TAILOR] == "claude-sonnet-5-5"


def test_transient_errors_in_the_gate_do_not_change_models():
    provider = ScriptedProvider(OK, [ProviderError("rate_limited"), triage_result(), triage_result()])
    outcome, _, settings = run({}, provider)
    assert outcome.gate.passed == 2 and outcome.gate.triage_model == "claude-haiku-5-5"
    assert settings.settings.ai.models[Tier.TRIAGE] == "claude-haiku-5-5"


@pytest.mark.parametrize(("error", "result"), [
    (ProviderError("bad_output"), "failed"), (ProviderError("bad_output", rejected=True), "failed"),
    (ProviderError("overloaded"), "busy"), (ProviderError("timeout"), "busy"), (LLMError("budget_stopped"), "skipped"),
])
def test_the_key_test_also_tries_one_full_evaluation(error, result):
    """The first real Gemini run passed the triage-only test while no evaluation could work."""
    provider = ScriptedProvider(OK, [triage_result()] * 3 + [error])
    outcome, _, settings = run({}, provider)
    assert outcome.ok and outcome.gate.passed == 3 and outcome.gate.evaluate == result
    assert settings.settings.ai.models[Tier.TRIAGE] == "claude-haiku-5-5"


def test_the_evaluation_sample_is_synthetic_and_every_sample_call_has_little_time():
    provider = ScriptedProvider(OK)
    seen, limits = [], []
    complete = provider.complete

    async def spy(req):
        seen.append(req)
        limits.append(call_time_limit.get())
        return await complete(req)

    provider.complete = spy
    run({}, provider)
    assert [r.prompt_name for r in seen] == ["triage"] * 3 + ["evaluate"]
    assert seen[3].tier is Tier.SCORE and seen[3].untrusted_text == GATE_POSTINGS[0]
    assert sum(limits) + 30 < TASK_TIMEOUT_S  # 30 s: the connection check before them


def test_the_key_test_never_uses_the_scarce_gemini_model():
    provider = ScriptedProvider(OK)
    tiers, complete = [], provider.complete

    async def spy(req):
        tiers.append(req.tier)
        return await complete(req)

    provider.complete = spy
    settings = FakeSettings({"provider": "gemini", "models": {"score": "gemini-3.8-flash", "tailor": "gemini-3.8-flash"}})
    outcome, _, _ = run({}, provider, settings=settings)
    assert outcome.gate.evaluate == "ok" and tiers == [Tier.TRIAGE] * 4


def test_ollama_is_not_asked_for_an_evaluation_it_does_not_support():
    provider = ScriptedProvider(OK)
    outcome, _, _ = run({"provider": "ollama"}, provider)
    assert outcome.gate.evaluate is None and provider.calls == 3


def test_a_rejected_triage_request_does_not_change_the_model():
    outcome, _, _ = run({}, ScriptedProvider(OK, [ProviderError("bad_output", rejected=True)]))
    assert outcome.gate.passed == 0 and outcome.gate.triage_model == "claude-haiku-5-5"


def test_gate_can_be_skipped():
    provider = ScriptedProvider(OK)
    outcome, _, _ = run({"run_gate": False}, provider)
    assert outcome.gate is None and provider.calls == 0


def test_testing_another_provider_does_not_touch_the_active_providers_status():
    provider = ScriptedProvider(TestResult(ok=False, status="invalid_key", models=[]))
    _, secrets, settings = run({"provider": "gemini"}, provider)
    assert settings.updates == [] and secrets.statuses[0][0] == "ai:gemini"


@pytest.mark.parametrize("field", ["api_key", "key", "secret", "token"])
def test_payload_cannot_carry_a_key(field):
    with pytest.raises(ValidationError):
        TestAiKeyPayload.model_validate({field: CANARY_KEY})


def test_handler_end_to_end_over_recorded_http_never_echoes_the_key():
    rec = Recorder(json_response(anthropic_message("OK")), json_response(fixture("anthropic_models.json")),
                   json_response(anthropic_message(json.dumps(GOOD_TRIAGE))))
    secrets, settings = FakeSecrets({"ai:anthropic": CANARY_KEY}), FakeSettings()
    handler.configure(handler.AiHandlerDeps(
        factory=lambda pid, models: AnthropicProvider(models=dict(models), secrets=secrets, transport=rec.transport, sleep=no_sleep),
        secrets=secrets, settings=settings, clock=FixedClock(), spender=memory_spender()))
    try:
        result = asyncio.run(handler.HANDLERS[handler.TaskKind.TEST_AI_KEY]({"provider": "anthropic"}))
    finally:
        handler.configure(None)
    assert result["ok"] and result["gate"]["passed"] == 3
    assert CANARY_KEY not in json.dumps(result) and CANARY_KEY not in json.dumps(settings.settings.model_dump(mode="json"), default=str)
    assert secrets.statuses == [("ai:anthropic", "ok", None)]
    assert all(CANARY_KEY not in r.content.decode() for r in rec.requests)


def test_handler_refuses_to_run_unwired_and_rejects_bad_payloads():
    handler.configure(None)
    with pytest.raises(RuntimeError):
        asyncio.run(handler.handle_test_ai_key({}))
    handler.configure(handler.AiHandlerDeps(factory=lambda p, m: ScriptedProvider(OK), secrets=FakeSecrets(),
                                            settings=FakeSettings(), clock=FixedClock(), spender=memory_spender()))
    try:
        with pytest.raises(ValidationError):
            asyncio.run(handler.handle_test_ai_key({"api_key": CANARY_KEY}))
    finally:
        handler.configure(None)


def test_default_models_are_the_documented_defaults():
    assert DEFAULT_MODELS[Tier.TRIAGE] == "claude-haiku-5-5"


def test_registry_discovers_and_invokes_the_async_handler():
    from jhp.worker.registry import load_handlers

    registry = load_handlers()
    assert registry.errors == []
    assert registry.get("test_ai_key") is handler.handle_test_ai_key
