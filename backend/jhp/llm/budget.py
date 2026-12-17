"""BudgetGuard: pre-call estimate and per-run / per-day / per-month caps (all USD figures are estimates)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

from contracts.models import Caps
from contracts.ports import LLMError, LLMRequest

from jhp.llm.catalog import Usage, load_catalog

CHARS_PER_TOKEN = 3.5
SAFETY_FACTOR = 1.25
WRAPPER_OVERHEAD_CHARS = 400


class TotalsPort(Protocol):
    def today(self) -> tuple[float, int]: ...

    def month(self) -> tuple[float, int]: ...


@dataclass(frozen=True)
class Estimate:
    tokens_in: int
    tokens_out: int
    usd: float

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out


def estimate_call(req: LLMRequest, model: str, provider: str) -> Estimate:
    """Worst case: no cache hit, every output token (plus thinking headroom) used."""
    catalog = load_catalog()
    chars = len(req.system) + sum(len(b) for b in req.prefix_blocks) + len(req.untrusted_text) + WRAPPER_OVERHEAD_CHARS
    tokens_in = math.ceil(chars / CHARS_PER_TOKEN * SAFETY_FACTOR)
    tokens_out = req.max_output_tokens + catalog.thinking_headroom(model, req.tier)
    usd = catalog.estimate_cost(model, provider, Usage(input_tokens=tokens_in, output_tokens=tokens_out))
    return Estimate(tokens_in, tokens_out, usd)


class BudgetGuard:
    """Run totals live in memory (one guard per run); day and month totals come from the persisted ledger."""

    def __init__(self, totals: TotalsPort) -> None:
        self._totals = totals
        self._run_usd = 0.0
        self._run_tokens = 0

    def reset_run(self) -> None:
        self._run_usd, self._run_tokens = 0.0, 0

    @property
    def run_totals(self) -> tuple[float, int]:
        return self._run_usd, self._run_tokens

    def check(self, est: Estimate, caps: Caps) -> None:
        day_usd, day_tokens = self._totals.today()
        month_usd, _ = self._totals.month()
        limits = (
            ("run spend cap", self._run_usd + est.usd, caps.usd_per_run),
            ("run token cap", self._run_tokens + est.tokens, caps.tokens_per_run),
            ("daily spend cap", day_usd + est.usd, caps.usd_per_day),
            ("daily token cap", day_tokens + est.tokens, caps.tokens_per_day),
            ("monthly spend cap", month_usd + est.usd, caps.usd_per_month),
        )
        for name, projected, limit in limits:
            if projected > limit:
                raise LLMError("budget_stopped", f"stopped at your {name}")

    def record(self, usd: float, tokens: int) -> None:
        self._run_usd += usd
        self._run_tokens += tokens
