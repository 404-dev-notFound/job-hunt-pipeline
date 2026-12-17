"""LLMRouter: tier -> model, circuit-breaker gate, llm_cache, BudgetGuard, ledger. Provider-agnostic.

One router instance serves one run (the per-run cap lives in its BudgetGuard); wiring builds a new one per
run or calls reset_run(). The router never sees keys: providers read them through the SecretStore.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from contracts.models import Tier
from contracts.ports import Clock, LLMError, LLMErrorCode, LLMProvider, LLMRequest, LLMResult, SettingsRepo, resolve_output_model

from jhp.llm.breaker import BLOCKING_STATUSES, CircuitBreaker
from jhp.llm.budget import BudgetGuard, estimate_call
from jhp.llm.catalog import load_catalog, model_for_tier
from jhp.llm.errors import ProviderError
from jhp.llm.ledger import CacheStore, UsageLedger, cache_key
from jhp.llm.schema import json_schema_for, parse_output

log = logging.getLogger("jhp.llm")

ProviderFactory = Callable[[str, dict[Tier, str]], LLMProvider]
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
        self._ledger = ledger
        self._cache = cache
        self._guard = guard
        self._breaker = breaker
        self._clock = clock
        self.stats = RouterStats()

    def reset_run(self) -> None:
        self._guard.reset_run()

    async def complete(self, req: LLMRequest) -> LLMResult:
        ai = self._settings.get().ai
        if ai.status in BLOCKING_STATUSES:  # a tripped breaker or a failed key test: no spend until re-tested
            raise LLMError(BLOCKED_CODE[ai.status], "AI is paused until the key is re-tested")
        provider_id = ai.provider
        if provider_id == "ollama" and req.tier not in OLLAMA_TIERS:
            raise LLMError("bad_output", "the local Ollama provider is limited to the triage tier")
        models = {tier: model_for_tier(tier, ai.models, ai.quality_opus, provider_id) for tier in Tier}
        model = models[req.tier]
        schema_json = str(json_schema_for(resolve_output_model(req.output_model)))
        key = cache_key(provider_id, model, req, schema_json)
        cached = self._lookup(key, req, model)
        if cached is not None:
            return cached
        self._guard.check(estimate_call(req, model, provider_id), ai.caps)
        provider = self._factory(provider_id, models)
        self.stats.calls += 1
        try:
            result = await provider.complete(req)
        except LLMError as exc:
            self._on_failure(exc, req, provider_id, model)
            raise
        self._breaker.on_success()
        self._spend(req, provider_id, result.model, result.tokens_in, result.tokens_out, result.tokens_cached,
                    result.est_cost_usd)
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

    def _on_failure(self, exc: LLMError, req: LLMRequest, provider_id: str, model: str) -> None:
        self.stats.errors[exc.code] = self.stats.errors.get(exc.code, 0) + 1
        spent = exc.spent if isinstance(exc, ProviderError) else None
        if spent is not None and (spent.total_in or spent.output_tokens):  # a failed repair still cost money
            cost = load_catalog().estimate_cost(model, provider_id, spent)
            self._spend(req, provider_id, model, spent.total_in, spent.output_tokens, spent.cache_read_tokens, cost)
        self._breaker.on_error(exc, provider_id)

    def _spend(self, req: LLMRequest, provider_id: str, model: str, tokens_in: int, tokens_out: int,
               tokens_cached: int, cost: float) -> None:
        self._guard.record(cost, tokens_in + tokens_out)
        self._ledger.record(run_step_id=req.run_step_id, provider=provider_id, model=model, tier=req.tier.value,
                            tokens_in=tokens_in, tokens_out=tokens_out, tokens_cached=tokens_cached, est_cost_usd=cost)
        log.info("llm spend provider=%s model=%s tier=%s tokens_in=%d tokens_out=%d usd=%.6f", provider_id, model,
                 req.tier.value, tokens_in, tokens_out, cost)

