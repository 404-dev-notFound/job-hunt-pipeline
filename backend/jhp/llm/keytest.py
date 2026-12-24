"""Key-test logic behind the test_ai_key task: one minimal call, status recorded, key never echoed.

The key is read by the provider through the SecretStore; the task payload carries only the provider name.
After a successful connection the cheap tier is exercised on three synthetic postings (the model gate); if
it cannot produce valid structured output, triage falls back to the SCORE-tier model.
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
from jhp.llm.prompts import PromptLibrary
from jhp.llm.spend import Spender

log = logging.getLogger("jhp.llm")
GATE_SIZE = 3
GATE_PROFILE = "Target roles: machine learning engineer. Locations: UAE or remote. Visa: needs employer sponsorship."
GATE_POSTINGS = (
    "Machine Learning Engineer at Example Analytics, Dubai (hybrid). Requires 3+ years of Python and model serving. "
    "Salary AED 30,000 to 40,000 per month. Visa sponsorship provided.",
    "Accountant at Example Retail, London (onsite). Requires CPA and 5 years of audit experience. No relocation and "
    "no visa support.",
    "Senior Data Scientist at Example Labs, remote worldwide. Python, statistics and experimentation. Pay not stated.",
)

ProviderName = Literal["anthropic", "gemini", "ollama", "claude_cli"]


class TestAiKeyPayload(Contract):
    """Task payload: the provider only. A key in a payload would be stored in the tasks table, so none is accepted."""

    __test__ = False

    provider: ProviderName | None = None
    run_gate: bool = True


class GateResult(Contract):
    passed: int = Field(ge=0)
    total: int = Field(ge=0)
    triage_model: str


class KeyTestOutcome(Contract):
    ok: bool
    status: SecretStatus
    models: list[str]
    detail: str | None
    gate: GateResult | None = None


ProviderFactory = Callable[[str, Mapping[Tier, str]], LLMProvider]


async def run_key_test(payload: TestAiKeyPayload, *, factory: ProviderFactory, secrets: SecretStore,
                       settings: SettingsRepo, clock: Clock, library: PromptLibrary | None = None,
                       spender: Spender | None = None) -> KeyTestOutcome:
    current = settings.get().ai
    provider_id = payload.provider or current.provider
    models = {tier: model_for_tier(tier, current.models, current.quality_opus, provider_id) for tier in Tier}
    provider = factory(provider_id, models)
    result = await provider.test_connection()
    secret_name = SECRET_FOR_PROVIDER.get(provider_id)
    if secret_name is not None:
        secrets.set_status(secret_name, result.status, clock.now(), None if result.ok else result.status)
    if result.ok and spender is not None and provider_id != "claude_cli":  # its probe is a status check, not a call
        spender.record_probe(provider_id, models[Tier.TRIAGE])
    gate = None
    if result.ok and payload.run_gate and provider_id != "claude_cli":  # the gate would spend subscription quota
        gate = await _model_gate(provider, provider_id, models, current.caps, library or PromptLibrary(), spender)
    if provider_id == current.provider:
        patch: dict[str, object] = {"status": result.status}
        if gate is not None and gate.triage_model != models[Tier.TRIAGE]:
            patch["models"] = {t.value: (gate.triage_model if t is Tier.TRIAGE else m) for t, m in models.items()}
        settings.update_section("ai", patch)
    log.info("ai key test provider=%s status=%s", provider_id, result.status)
    return KeyTestOutcome(ok=result.ok, status=result.status, models=result.models, detail=result.detail, gate=gate)


async def _model_gate(provider: LLMProvider, provider_id: str, models: Mapping[Tier, str], caps: Caps,
                      library: PromptLibrary, spender: Spender | None) -> GateResult:
    passed = invalid = 0
    for posting in GATE_POSTINGS[:GATE_SIZE]:
        request = library.build_request("triage", untrusted_text=posting, context={"profile_summary": GATE_PROFILE})
        try:
            if spender is None:
                await provider.complete(request)
            else:  # capped and ledgered like any other call
                await spender.run(request, provider_id=provider_id, model=models[Tier.TRIAGE], caps=caps,
                                  call=lambda r=request: provider.complete(r))
            passed += 1
        except LLMError as exc:
            invalid += exc.code == "bad_output"  # transient errors (rate limit, network) say nothing about the model
            log.warning("model gate call failed code=%s", exc.code)
    triage_model = models[Tier.TRIAGE]
    fallback = models[Tier.SCORE]
    if invalid and fallback != triage_model:
        triage_model = fallback  # the cheap tier cannot hold the schema: triage with the SCORE-tier model
    return GateResult(passed=passed, total=GATE_SIZE, triage_model=triage_model)
