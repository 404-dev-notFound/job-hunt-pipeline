"""Spender: one place that reserves budget, runs a provider call, writes the ai_usage row and settles.

Router and the key test both go through it, so every billable call is capped and ledgered.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from contracts.models import Caps, Tier
from contracts.ports import LLMError, LLMRequest, LLMResult, TestResult

from jhp.llm.attempts import AttemptGate, current_attempt_gate
from jhp.llm.budget import CALLS_PER_REQUEST, BudgetGuard, Estimate, estimate_call
from jhp.llm.catalog import Usage, load_catalog
from jhp.llm.errors import ProviderError
from jhp.llm.ledger import UsageLedger
from jhp.pipeline.context import current_run_step_id, pricing_sources

log = logging.getLogger("jhp.llm")
CALL_CAPPED_PROVIDERS = {"claude_cli": 200}  # no dollars on a subscription: the daily cap counts call ATTEMPTS
PROBE_USAGE = Usage(input_tokens=30, output_tokens=16)  # the key-test connection check is one tiny call


class Spender:
    def __init__(self, ledger: UsageLedger, guard: BudgetGuard) -> None:
        self._ledger = ledger
        self._guard = guard

    @property
    def guard(self) -> BudgetGuard:
        return self._guard

    def reset_run(self) -> None:
        self._guard.reset_run()

    async def run(self, req: LLMRequest, *, provider_id: str, model: str, caps: Caps,
                  call: Callable[[], Awaitable[LLMResult]], base_url: str | None = None) -> LLMResult:
        limit = CALL_CAPPED_PROVIDERS.get(provider_id)
        if limit is not None and self._ledger.calls_today(provider_id) >= limit:
            raise LLMError("budget_stopped", "stopped at your daily call cap")
        estimate = estimate_call(req, model, provider_id, base_url)
        reservation = self._guard.reserve(estimate, caps)
        usd, tokens = 0.0, 0
        gate_token = None
        if limit is not None:  # the provider counts every attempt it makes (retry, repair, timeout) through this gate
            step = req.run_step_id if req.run_step_id is not None else current_run_step_id.get()
            gate_token = current_attempt_gate.set(AttemptGate(self._ledger, provider=provider_id, model=model,
                                                              tier=req.tier.value, run_step_id=step, limit=limit))
        try:
            result = await call()
        except LLMError as exc:
            spent = exc.spent if isinstance(exc, ProviderError) else None
            tokens_in = tokens_out = cached = 0
            if spent is not None and (spent.total_in or spent.output_tokens):  # a failed repair still cost money
                usd = (exc.spent_usd if isinstance(exc, ProviderError) and exc.spent_usd is not None
                       else load_catalog().estimate_cost(model, provider_id, spent, base_url))
                tokens_in, tokens_out, cached = spent.total_in, spent.output_tokens, spent.cache_read_tokens
            if limit is None and (exc.code == "timeout" or (isinstance(exc, ProviderError) and exc.maybe_billed)):
                # The provider answered nothing, but the request may have been generated and billed. Book one send's
                # worst case so the run, day and month caps see it (a job that always times out cannot run free).
                # (A call-capped provider books every attempt, timeouts included, through its attempt gate.)
                if provider_id == "openai_compatible" and (labels := pricing_sources.get()) is not None:
                    labels.add(load_catalog().pricing_label(model, base_url))
                usd += estimate.usd / CALLS_PER_REQUEST
                tokens_in += estimate.tokens_in // CALLS_PER_REQUEST
                tokens_out += estimate.tokens_out // CALLS_PER_REQUEST
            tokens = tokens_in + tokens_out
            if tokens:
                self._ledger_row(req, provider_id, model, tokens_in, tokens_out, cached, usd)
            raise
        except asyncio.CancelledError:
            # The task time limit or a shutdown cut the call off, and it is not known which request was in flight (the
            # first or the repair): book the whole reservation.
            if limit is None:
                usd, tokens = estimate.usd, estimate.tokens
                self._ledger_row(req, provider_id, model, estimate.tokens_in, estimate.tokens_out, 0, usd)
            raise
        else:
            usd, tokens = result.est_cost_usd, result.tokens_in + result.tokens_out
            self._ledger_row(req, provider_id, result.model, result.tokens_in, result.tokens_out, result.tokens_cached, usd)
            return result
        finally:
            if gate_token is not None:
                current_attempt_gate.reset(gate_token)
            self._guard.settle(reservation, usd, tokens)

    async def capped_probe(self, provider_id: str, model: str, caps: Caps,
                           probe: Callable[[], Awaitable[TestResult]], base_url: str | None = None) -> TestResult:
        cost = load_catalog().estimate_cost(model, provider_id, PROBE_USAGE, base_url)
        estimate = Estimate(PROBE_USAGE.total_in, PROBE_USAGE.output_tokens, cost)
        hold = self._guard.reserve(estimate, caps)
        spent = False
        try:
            result = await probe()
            spent = result.ok or result.status == "network"
            return result
        except asyncio.CancelledError:
            spent = True
            raise
        finally:
            try:
                if spent:
                    self.record_probe(provider_id, model, base_url)
            finally:
                self._guard.settle(hold, cost if spent else 0, estimate.tokens if spent else 0)

    def record_probe(self, provider_id: str, model: str, base_url: str | None = None) -> None:
        """Ledger the key-test connection call (a successful probe made one tiny paid request)."""
        cost = load_catalog().estimate_cost(model, provider_id, PROBE_USAGE, base_url)
        self._ledger.record(run_step_id=current_run_step_id.get(), provider=provider_id, model=model,
                            tier=Tier.TRIAGE.value, tokens_in=PROBE_USAGE.input_tokens,
                            tokens_out=PROBE_USAGE.output_tokens, tokens_cached=0, est_cost_usd=cost)

    def _ledger_row(self, req: LLMRequest, provider_id: str, model: str, tokens_in: int, tokens_out: int,
                    tokens_cached: int, cost: float) -> None:
        step = req.run_step_id if req.run_step_id is not None else current_run_step_id.get()
        self._ledger.record(run_step_id=step, provider=provider_id, model=model, tier=req.tier.value,
                            tokens_in=tokens_in, tokens_out=tokens_out, tokens_cached=tokens_cached, est_cost_usd=cost)
        log.info("llm spend provider=%s model=%s tier=%s tokens_in=%d tokens_out=%d usd=%.6f", provider_id, model,
                 req.tier.value, tokens_in, tokens_out, cost)
