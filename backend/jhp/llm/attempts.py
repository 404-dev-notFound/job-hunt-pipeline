"""Per-attempt call counting for providers that are capped by CALLS (the Claude subscription bridge).

A subscription has no dollars to cap, so the daily cap counts every attempt that may start a `claude` process:
the first call, the repair call, and a retry after a timeout. The provider announces each attempt BEFORE it sends
it (reserve-before-send); the row is written even when the attempt then fails, times out or returns unusable output.
The gate is handed to the provider through a context variable set by Spender.run, so every billable path that goes
through the Spender is counted and a provider used without it cannot run (fail closed).
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Protocol

from jhp.llm.errors import ProviderError

ATTEMPT_MARK = ":attempt"


class AttemptLedger(Protocol):
    def reserve_attempt(self, *, provider: str, model: str, tier: str, run_step_id: int | None, limit: int) -> bool: ...


class AttemptGate:
    def __init__(self, ledger: AttemptLedger, *, provider: str, model: str, tier: str, run_step_id: int | None,
                 limit: int) -> None:
        self._ledger = ledger
        self._provider, self._model, self._tier = provider, model, tier
        self._run_step_id, self._limit = run_step_id, limit

    def begin(self) -> None:
        """Counts one attempt, or raises when the daily call cap is already reached (nothing is sent then)."""
        if not self._ledger.reserve_attempt(provider=self._provider, model=self._model, tier=self._tier,
                                            run_step_id=self._run_step_id, limit=self._limit):
            raise ProviderError("budget_stopped", "stopped at your daily call cap")


current_attempt_gate: ContextVar[AttemptGate | None] = ContextVar("jhp_llm_attempt_gate", default=None)


def begin_attempt() -> None:
    """Called by a call-capped provider before each send. No gate (provider used outside the Spender) = refused."""
    gate = current_attempt_gate.get()
    if gate is None:
        raise ProviderError("budget_stopped", "this provider can only run through the spend gate")
    gate.begin()
