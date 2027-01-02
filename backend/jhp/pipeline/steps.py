"""One run_steps row per unit of work: begin (idempotent), run, finish, emit. Crashes leave the row 'running'."""
from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from contracts.api_models import SseRunStep
from contracts.models import Run
from contracts.ports import LLMError
from jhp.llm.errors import PROVIDER_REJECTED, QUOTA_EXHAUSTED, stored_code
from jhp.llm.budget import RunSpendLimit
from jhp.pipeline.context import current_run_id, current_run_step_id, pricing_sources
from jhp.pipeline.redact import error_detail
from jhp.pipeline.services import Services, acall
from jhp.pipeline.store import RUN_LEVEL, RunStore

log = logging.getLogger("jhp.pipeline")
_JOB_ID = re.compile(r"^J-\d{4,}$")
AI_STOP_CODES = ("budget_stopped", "no_credit", "invalid_key")
MAX_REJECTED_PER_RUN = 3  # these never count against a job, so the run bounds them; one odd posting does not stop it
REJECTED_NOTE = "the AI provider rejected requests of this app: a bug in this app, not in your jobs"


@dataclass(frozen=True)
class Skip:
    """Returned by a step body to finish the step as 'skipped' with a reason (not a failure)."""

    reason: str


@dataclass(frozen=True)
class StepResult:
    status: str  # succeeded | skipped | failed | budget_stopped | done_before
    value: Any = None
    error_code: str | None = None


class StepRunner:
    def __init__(self, svc: Services, store: RunStore, run: Run) -> None:
        self.svc, self.store, self.run = svc, store, run
        self.ai_stop: str | None = None
        self.failures: list[str] = []
        self.notes: list[str] = []
        self.prices: set[str] = set()
        self._rejected = 0

    @property
    def budget_stopped(self) -> bool:
        return self.ai_stop == "budget_stopped"

    def _emit(self, name: str, status: str, job_id: str) -> None:
        try:
            self.svc.events.emit(SseRunStep(type="run_step", run_id=self.run.id, step=name[:40], status=status,
                                            job_id=job_id if _JOB_ID.match(job_id) else None))
        except Exception:
            log.exception("event emit failed", extra={"step": name})

    def _check_budget(self) -> str | None:
        if self.ai_stop:
            return self.ai_stop
        if self.svc.budget is not None:
            verdict = self.svc.budget.check(self.run.id)
            if not verdict.ok:
                self.ai_stop = "budget_stopped"
        return self.ai_stop

    async def step(self, name: str, body: Callable[[], Awaitable[Any] | Any], job_id: str = RUN_LEVEL,
                   kind: str = "stage", ai: bool = False) -> StepResult:
        clock = self.svc.clock
        state = self.store.begin_step(self.run.id, name, job_id, kind, clock.now())
        if state.done:
            return StepResult("done_before")
        if state.exhausted:
            self.failures.append(f"{name}: attempts exhausted")
            self._emit(name, "failed", job_id)
            return StepResult("failed", error_code="attempts_exhausted")
        if ai and self._check_budget():
            code = self.ai_stop or "budget_stopped"
            self.store.finish_step(state.id, "budget_stopped", clock.now(), error_code=code)
            self._emit(name, "budget_stopped", job_id)
            return StepResult("budget_stopped", error_code=code)
        self._emit(name, "running", job_id)
        token_prices = pricing_sources.set(self.prices)
        token_step = current_run_step_id.set(state.id)
        token_run = current_run_id.set(self.run.id)
        try:
            value = await acall(body)
        except LLMError as exc:
            return self._failed(state.id, name, job_id, stored_code(exc), exc, stop=self._stops_ai(exc))
        except Exception as exc:  # a failing step never aborts the run: it is recorded and the run goes on
            return self._failed(state.id, name, job_id, type(exc).__name__, exc)
        finally:
            pricing_sources.reset(token_prices)
            current_run_step_id.reset(token_step)
            current_run_id.reset(token_run)
        if isinstance(value, Skip):
            self.store.finish_step(state.id, "skipped", clock.now(), error_code=value.reason[:60])
            self._emit(name, "skipped", job_id)
            return StepResult("skipped", value, value.reason)
        self.store.finish_step(state.id, "succeeded", clock.now())
        self._emit(name, "succeeded", job_id)
        return StepResult("succeeded", value)

    def _stops_ai(self, exc: LLMError) -> bool:
        """Whether this error ends the AI work of the whole run."""
        code = stored_code(exc)
        if isinstance(exc, RunSpendLimit):
            self.notes.insert(0, str(exc))
        if code == QUOTA_EXHAUSTED:
            self.notes.append(str(exc))  # one of our own texts: it says when the day starts again
        if code != PROVIDER_REJECTED:
            return code == QUOTA_EXHAUSTED or code in AI_STOP_CODES
        self._rejected += 1
        if self._rejected == MAX_REJECTED_PER_RUN:
            self.notes.append(REJECTED_NOTE)
        return self._rejected >= MAX_REJECTED_PER_RUN

    def _failed(self, step_id: int, name: str, job_id: str, code: str, exc: BaseException, stop: bool = False) -> StepResult:
        status = "budget_stopped" if code == "budget_stopped" else "failed"
        if stop:
            self.ai_stop = code
        detail = error_detail(exc)
        self.store.finish_step(step_id, status, self.svc.clock.now(), error_code=code[:60], error_detail=detail)
        if status == "failed":
            self.failures.append(f"{name}: {code}")
        log.warning("step failed", extra={"run_id": self.run.id, "step": name, "job_id": job_id, "code": code})
        self._emit(name, status, job_id)
        return StepResult(status, error_code=code)
