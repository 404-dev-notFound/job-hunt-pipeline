"""LLMRouter: tier -> model, circuit-breaker gate, llm_cache, BudgetGuard, ledger. Provider-agnostic.

One router instance serves one run (the per-run cap lives in its BudgetGuard); wiring builds a new one per
run or calls reset_run(). The router never sees keys: providers read them through the SecretStore.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from contracts.models import Tier
from contracts.ports import Clock, LLMError, LLMErrorCode, LLMProvider, LLMRequest, LLMResult, SettingsRepo, resolve_output_model

from jhp.llm.breaker import BLOCKING_STATUSES, CircuitBreaker
from jhp.llm.budget import BudgetGuard
from jhp.llm.catalog import load_catalog, model_for_tier
from jhp.llm.ledger import CacheStore, UsageLedger, cache_key
from jhp.llm.schema import json_schema_for, parse_output
from jhp.llm.spend import Spender

log = logging.getLogger("jhp.llm")

ProviderFactory = Callable[..., LLMProvider]
OLLAMA_TIERS = frozenset({Tier.TRIAGE})
BLOCKED_CODE: dict[str, LLMErrorCode] = {"invalid_key": "invalid_key", "no_credit": "no_credit", "org_not_allowed": "invalid_key"}


@dataclass
class RouterStats:
    cache_hits: int = 0
    cache_misses: int = 0
    calls: int = 0
    errors: dict[str, int] = field(default_factory=dict)


class Router:
    def __init__(self, *, settings: SettingsRepo, factory: ProviderFactory, ledger: UsageLedger, cache: CacheStore,
                 guard: BudgetGuard, breaker: CircuitBreaker, clock: Clock) -> None:
        self._settings = settings
        self._factory = factory
        self._cache = cache
        self._breaker = breaker
        self._clock = clock
        self.spender = Spender(ledger, guard)
        self.stats = RouterStats()

    def reset_run(self) -> None:
        self.spender.reset_run()

    async def complete(self, req: LLMRequest) -> LLMResult:
        ai = self._settings.get().ai
        if ai.status in BLOCKING_STATUSES:  # a tripped breaker or a failed key test: no spend until re-tested
            raise LLMError(BLOCKED_CODE[ai.status], "AI is paused until the key is re-tested")
        provider_id = ai.provider
        if provider_id == "ollama" and req.tier not in OLLAMA_TIERS:
            raise LLMError("bad_output", "the local Ollama provider is limited to the triage tier")
        base_url = ai.compatible_base_url if provider_id == "openai_compatible" else None
        if provider_id == "openai_compatible":
            if not base_url or not ai.compatible_model or ai.status != "ok":
                raise LLMError("invalid_key", "test the OpenAI-compatible connection before using it")
            models = dict.fromkeys(Tier, ai.compatible_model)
        else:
            models = {tier: model_for_tier(tier, ai.models, ai.quality_opus, provider_id) for tier in Tier}
        better = load_catalog().better_model(provider_id, req.prompt_name, req.tier, models[req.tier])
        model = better[0] if better else models[req.tier]  # the dearest one that may answer: it is what gets reserved
        schema_json = str(json_schema_for(resolve_output_model(req.output_model)))
        key = cache_key(f"{provider_id}:{base_url}" if base_url else provider_id, model, req, schema_json)
        cached = self._lookup(key, req, model)
        if cached is not None:
            return cached
        self.stats.calls += 1

        def call() -> Awaitable[LLMResult]:  # the provider is built only once the budget has been reserved
            kwargs = {"base_url": base_url} if base_url else {}
            return self._factory(provider_id, models, **kwargs).complete(req)

        try:
            result = await self.spender.run(req, provider_id=provider_id, model=model, caps=ai.caps, call=call, base_url=base_url)
        except LLMError as exc:
            if exc.code != "budget_stopped":
                self.stats.errors[exc.code] = self.stats.errors.get(exc.code, 0) + 1
                self._breaker.on_error(exc, provider_id)
            raise
        self._breaker.on_success()
        self._cache.put(key, {"parsed": result.parsed, "model": result.model})
        return result

    def _lookup(self, key: str, req: LLMRequest, model: str) -> LLMResult | None:
        entry = self._cache.get(key)
        parsed = None
        if entry is not None:
            parsed = parse_output(json.dumps(entry.get("parsed")), resolve_output_model(req.output_model))
        if parsed is None:
            self.stats.cache_misses += 1
            return None
        self.stats.cache_hits += 1
        return LLMResult(parsed=parsed, model=str(entry.get("model", model)) if entry else model, tokens_in=0,
                         tokens_out=0, tokens_cached=0, est_cost_usd=0.0)
