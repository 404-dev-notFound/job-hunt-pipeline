"""Key-test logic behind the test_ai_key task: one minimal call, status recorded, key never echoed.

The key is read by the provider through the SecretStore; the task payload carries only the provider name.
After a successful connection the cheap tier is exercised on three synthetic postings (the model gate); if
it cannot produce valid structured output, triage falls back to the SCORE-tier model. One full evaluation follows,
because its much larger answer schema can fail where triage works; its result is reported, it changes no setting.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Literal

from contracts.models import Caps, Contract, SecretStatus, Tier
from contracts.ports import Clock, LLMError, LLMProvider, SecretStore, SettingsRepo
from pydantic import Field

from jhp.llm.breaker import SECRET_FOR_PROVIDER
from jhp.llm.catalog import model_for_tier
from jhp.llm.errors import stored_code
from jhp.llm.governor import DailyCalls
from jhp.llm.pacing import limit_call_time
from jhp.llm.prompts import PromptLibrary
from jhp.llm.spend import Spender

log = logging.getLogger("jhp.llm")
GATE_SIZE = 3
TRIAGE_CALL_S, EVALUATE_CALL_S = 50.0, 100.0  # all sample calls together end before the worker's 300 s task limit
GATE_PROFILE = "Target roles: machine learning engineer. Locations: UAE or remote. Visa: needs employer sponsorship."
GATE_POSTINGS = (
    "Machine Learning Engineer at Example Analytics, Dubai (hybrid). Requires 3+ years of Python and model serving. "
    "Salary AED 30,000 to 40,000 per month. Visa sponsorship provided.",
    "Accountant at Example Retail, London (onsite). Requires CPA and 5 years of audit experience. No relocation and "
    "no visa support.",
    "Senior Data Scientist at Example Labs, remote worldwide. Python, statistics and experimentation. Pay not stated.",
)

ProviderName = Literal["anthropic", "gemini", "ollama", "claude_cli", "openai_compatible"]


class TestAiKeyPayload(Contract):
    """Task payload: the provider only. A key in a payload would be stored in the tasks table, so none is accepted."""

    __test__ = False

    provider: ProviderName | None = None
    run_gate: bool = True


EvaluateCheck = Literal["ok", "failed", "busy", "skipped"]


class GateResult(Contract):
    passed: int = Field(ge=0)
    total: int = Field(ge=0)
    triage_model: str
    evaluate: EvaluateCheck | None = None  # None: the provider does not do evaluations


class DailyResult(Contract):
    jobs: int = Field(ge=0)
    better_cvs: int = Field(ge=0)


class KeyTestOutcome(Contract):
    ok: bool
    status: SecretStatus
    models: list[str]
    detail: str | None
    gate: GateResult | None = None
    daily: DailyResult | None = None  # Gemini only: what the daily request limits are enough for


ProviderFactory = Callable[..., LLMProvider]


async def run_key_test(payload: TestAiKeyPayload, *, factory: ProviderFactory, secrets: SecretStore,
                       settings: SettingsRepo, clock: Clock, spender: Spender,
                       library: PromptLibrary | None = None, daily: DailyCalls | None = None) -> KeyTestOutcome:
    current = settings.get().ai
    provider_id = payload.provider or current.provider
    secret_name = SECRET_FOR_PROVIDER.get(provider_id)
    base_url = current.compatible_base_url if provider_id == "openai_compatible" else None
    if provider_id == "openai_compatible":
        if current.provider != provider_id or not base_url or not current.compatible_model:
            return KeyTestOutcome(ok=False, status="untested", models=[], detail="Enter the API base URL and model.")
        models = dict.fromkeys(Tier, current.compatible_model)
        provider = factory(provider_id, models, base_url=base_url)
    else:
        models = {tier: model_for_tier(tier, current.models, current.quality_opus, provider_id) for tier in Tier}
        provider = factory(provider_id, models)
    if base_url:
        try:
            result = await spender.capped_probe(provider_id, models[Tier.TRIAGE], current.caps, provider.test_connection, base_url)
        except LLMError as exc:
            return KeyTestOutcome(ok=False, status="untested", models=[], detail=str(exc))
    else:
        result = await provider.test_connection()
        if result.ok and provider_id != "claude_cli":  # its probe is a status check
            spender.record_probe(provider_id, models[Tier.TRIAGE])
    gate = None
    if result.ok and payload.run_gate and provider_id != "claude_cli":  # the gate would spend subscription quota
        gate = await _model_gate(provider, provider_id, models, current.caps, library or PromptLibrary(), spender)
    ok, status = result.ok, result.status
    if base_url and gate is not None and (gate.evaluate == "failed" or (gate.passed == 0 and gate.evaluate != "ok")):
        ok, status = False, "untested"
    if secret_name is not None:
        secrets.set_status(secret_name, status, clock.now(), None if ok else status)
    latest = settings.get().ai if base_url else current
    if provider_id == latest.provider and (
        not base_url or (latest.compatible_base_url, latest.compatible_model) == (base_url, current.compatible_model)
    ):
        patch: dict[str, object] = {"status": status}
        if gate is not None and gate.triage_model != models[Tier.TRIAGE]:
            patch["models"] = {t.value: (gate.triage_model if t is Tier.TRIAGE else m) for t, m in models.items()}
        settings.update_section("ai", patch)
    log.info("ai key test provider=%s status=%s", provider_id, status)
    plan = daily.plan() if daily is not None and result.ok and provider_id == "gemini" else None
    return KeyTestOutcome(ok=ok, status=status, models=result.models, detail=result.detail, gate=gate,
                          daily=DailyResult(jobs=plan.jobs, better_cvs=plan.better_cvs) if plan else None)


async def _model_gate(provider: LLMProvider, provider_id: str, models: Mapping[Tier, str], caps: Caps,
                      library: PromptLibrary, spender: Spender) -> GateResult:
    passed = invalid = 0
    for posting in GATE_POSTINGS[:GATE_SIZE]:
        request = library.build_request("triage", untrusted_text=posting, context={"profile_summary": GATE_PROFILE})
        try:
            with limit_call_time(TRIAGE_CALL_S):  # capped and ledgered like any other call
                await spender.run(request, provider_id=provider_id, model=models[Tier.TRIAGE], caps=caps,
                                  base_url=getattr(provider, "pricing_base", None), call=lambda r=request: provider.complete(r))
            passed += 1
        except LLMError as exc:
            invalid += stored_code(exc) == "bad_output"  # rate limits, network and rejected requests say nothing about the model
            log.warning("model gate call failed code=%s", stored_code(exc))
    triage_model = models[Tier.TRIAGE]
    fallback = models[Tier.SCORE]
    if invalid and fallback != triage_model:
        triage_model = fallback  # the cheap tier cannot hold the schema: triage with the SCORE-tier model
    evaluate = None
    if provider_id != "ollama":  # it only does triage
        # A larger Gemini model has few requests a day: the test must not use one up.
        tier = Tier.TRIAGE if provider_id == "gemini" else Tier.SCORE
        evaluate = await _evaluate_check(provider, provider_id, tier, models[tier], caps, library, spender)
    return GateResult(passed=passed, total=GATE_SIZE, triage_model=triage_model, evaluate=evaluate)


async def _evaluate_check(provider: LLMProvider, provider_id: str, tier: Tier, model: str, caps: Caps,
                          library: PromptLibrary, spender: Spender) -> EvaluateCheck:
    request = library.build_request("evaluate", untrusted_text=GATE_POSTINGS[0], context={"profile_summary": GATE_PROFILE},
                                    tier=tier)
    try:
        with limit_call_time(EVALUATE_CALL_S):
            await spender.run(request, provider_id=provider_id, model=model, caps=caps,
                              base_url=getattr(provider, "pricing_base", None), call=lambda: provider.complete(request))
    except LLMError as exc:
        log.warning("model gate evaluation failed code=%s", stored_code(exc))
        if exc.code == "budget_stopped":
            return "skipped"
        return "failed" if exc.code == "bad_output" else "busy"
    return "ok"
