"""BudgetGuard: pre-call estimate, reservations and per-run / per-day / per-month caps (USD figures are estimates)."""
from __future__ import annotations

import json
import math
import threading
from dataclasses import dataclass
from typing import Protocol

from contracts.models import Caps
from contracts.ports import LLMError, LLMRequest, resolve_output_model

from jhp.llm.catalog import Usage, load_catalog
from jhp.llm.schema import json_schema_for
from jhp.pipeline.context import current_run_id, current_task_id

CHARS_PER_TOKEN = 3.5
SAFETY_FACTOR = 1.25
WRAPPER_OVERHEAD_CHARS = 400
CALLS_PER_REQUEST = 2  # the call itself plus the single repair retry the provider may make


class TotalsPort(Protocol):
    def today(self) -> tuple[float, int]: ...

    def month(self) -> tuple[float, int]: ...

    def run(self, run_id: int) -> tuple[float, int]: ...


@dataclass(frozen=True)
class Estimate:
    tokens_in: int
    tokens_out: int
    usd: float

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out


@dataclass(frozen=True)
class Reservation:
    """What a call may still spend: counted against every cap until it settles with the actual figures."""

    usd: float
    tokens: int
    run_key: int | None


class RunSpendLimit(LLMError):
    """Only locally formatted amounts may be shown in run notes."""


def estimate_call(req: LLMRequest, model: str, provider: str, base_url: str | None = None) -> Estimate:
    """Worst case: no cache hit, every output token (plus thinking headroom) used, and one repair call."""
    catalog = load_catalog()
    chars = len(req.system) + sum(len(b) for b in req.prefix_blocks) + len(req.untrusted_text) + WRAPPER_OVERHEAD_CHARS
    if provider == "openai_compatible":
        schema = json_schema_for(resolve_output_model(req.output_model))
        chars += 2 * len(json.dumps(schema, ensure_ascii=True, separators=(",", ":")))
    tokens_in = math.ceil(chars / CHARS_PER_TOKEN * SAFETY_FACTOR)
    tokens_out = req.max_output_tokens + catalog.thinking_headroom(model, req.tier)
    one = catalog.estimate_cost(model, provider, Usage(input_tokens=tokens_in, output_tokens=tokens_out), base_url)
    return Estimate(tokens_in * CALLS_PER_REQUEST, tokens_out * CALLS_PER_REQUEST, one * CALLS_PER_REQUEST)


class BudgetGuard:
    """Day and month totals come from the persisted ledger; per-run totals live in memory, keyed by the ambient
    run id (jhp.pipeline.context), so concurrent runs and later runs do not share a tally. The first reservation of a run in
    this process starts from the ledger, so a run resumed after a restart does not get a fresh cap. reserve() checks and
    reserves in one synchronous step, so concurrent callers cannot all pass the same remaining budget."""

    def __init__(self, totals: TotalsPort) -> None:
        self._totals = totals
        self._lock = threading.Lock()
        self._run: dict[int | None, tuple[float, int]] = {}
        self._pending_usd = 0.0
        self._pending_tokens = 0
        self._pending_run: dict[int | None, tuple[float, int]] = {}
        self._task: int | None = None

    def reset_run(self) -> None:
        with self._lock:
            self._run.clear()

    @property
    def run_totals(self) -> tuple[float, int]:
        return self._run.get(current_run_id.get(), (0.0, 0))

    def reserve(self, est: Estimate, caps: Caps) -> Reservation:
        key = current_run_id.get()
        with self._lock:
            self._start_task(key)
            day_usd, day_tokens = self._totals.today()
            month_usd, _ = self._totals.month()
            if key is not None and key not in self._run:
                self._run[key] = self._totals.run(key)
            run_usd, run_tokens = self._run.get(key, (0.0, 0))
            run_pending_usd, run_pending_tokens = self._pending_run.get(key, (0.0, 0))
            all_usd, all_tokens = self._pending_usd + est.usd, self._pending_tokens + est.tokens
            limits = (
                ("run spend cap", run_usd + run_pending_usd + est.usd, caps.usd_per_run),
                ("run token cap", run_tokens + run_pending_tokens + est.tokens, caps.tokens_per_run),
                ("daily spend cap", day_usd + all_usd, caps.usd_per_day),
                ("daily token cap", day_tokens + all_tokens, caps.tokens_per_day),
                ("monthly spend cap", month_usd + all_usd, caps.usd_per_month),
            )
            for name, projected, limit in limits:
                if projected > limit:
                    if name == "run spend cap":
                        left = max(0, limit - run_usd - run_pending_usd)
                        raise RunSpendLimit("budget_stopped", f"stopped at your run spend cap. Recorded ${run_usd:.4f}, "
                                            f"available ${left:.4f}, next reservation ${est.usd:.4f} including repair.")
                    raise LLMError("budget_stopped", f"stopped at your {name}")
            self._pending_usd, self._pending_tokens = all_usd, all_tokens
            self._pending_run[key] = (run_pending_usd + est.usd, run_pending_tokens + est.tokens)
            return Reservation(est.usd, est.tokens, key)

    def _start_task(self, key: int | None) -> None:
        """Outside a run (key test, CV parse, template proposal) the per-run caps apply to each queued task: the tally
        starts again with the next task instead of growing until the worker restarts. Day and month caps are unaffected.
        Reservations still pending are kept. Call with the lock held."""
        task = current_task_id.get()
        if key is None and task is not None and task != self._task:
            self._task = task
            self._run.pop(None, None)

    def settle(self, reservation: Reservation, usd: float, tokens: int) -> None:
        """Release the reservation and add what was really spent to the run tally (call after the ledger row)."""
        with self._lock:
            self._pending_usd = max(self._pending_usd - reservation.usd, 0.0)
            self._pending_tokens = max(self._pending_tokens - reservation.tokens, 0)
            pend_usd, pend_tokens = self._pending_run.get(reservation.run_key, (0.0, 0))
            self._pending_run[reservation.run_key] = (max(pend_usd - reservation.usd, 0.0),
                                                      max(pend_tokens - reservation.tokens, 0))
            run_usd, run_tokens = self._run.get(reservation.run_key, (0.0, 0))
            self._run[reservation.run_key] = (run_usd + usd, run_tokens + tokens)
