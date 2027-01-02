"""The deterministic pipeline (runbook steps 1-8 as explicit, resumable run_steps).

    read_user_edits, scan, alerts, ingest, refilter, liveness_sweep, describe, triage, evaluate, select_top,
    prepare (prepare_folder, tailor_cv, answers, apollo_contacts, outreach, finalize_job), export, finalize

`execute` is safe to call again for a run that crashed: finished steps are skipped (run_steps is the idempotency
ledger), so nothing is scanned, scored, tailored or drafted twice. After MAX_STEP_ATTEMPTS attempts of the run
itself (the original plus two resumes) the run is closed as 'partial' instead of looping forever.
"""
from __future__ import annotations

import logging

from contracts.api_models import SseRunFinished, SseRunStarted
from contracts.models import Run, RunStatus
from jhp.pipeline import describe_stage, discover, prepare_stage, scoring_stage
from jhp.pipeline.services import Services
from jhp.pipeline.steps import Skip, StepRunner
from jhp.pipeline.store import MAX_STEP_ATTEMPTS, RunStore

log = logging.getLogger("jhp.pipeline")
RUN_STEP = "run"


class PipelineRunner:
    def __init__(self, svc: Services, store: RunStore | None = None) -> None:
        self.svc = svc
        self.store = store or RunStore(svc.engine)

    async def execute(self, run: Run) -> RunStatus:
        now = self.svc.clock.now()
        marker = self.store.begin_step(run.id, RUN_STEP, "", "run", now)
        if marker.exhausted:
            return self._close(run, StepRunner(self.svc, self.store, run), "partial",
                               f"resume limit reached after {MAX_STEP_ATTEMPTS} attempts")
        if marker.attempts == 1:
            self.svc.events.emit(SseRunStarted(type="run_started", run_id=run.id, trigger=run.trigger))
        ctx = StepRunner(self.svc, self.store, run)
        profile = self.svc.profile.get()
        await discover.discover(ctx)
        await describe_stage.describe(ctx)
        await scoring_stage.triage(ctx, profile)
        await scoring_stage.evaluate(ctx, profile)
        await scoring_stage.select_top(ctx, profile)
        await prepare_stage.prepare(ctx)
        await self._export(ctx)
        status = self._final_status(ctx)
        self.store.finish_step(marker.id, "succeeded", self.svc.clock.now())
        return self._close(run, ctx, status, None)

    async def _export(self, ctx: StepRunner) -> None:
        exporter = ctx.svc.exporter
        if exporter is None or ctx.run.dry_run:
            await ctx.step("export", lambda: Skip("dry_run" if ctx.run.dry_run else "not_configured"))
            return

        def body():
            note = exporter.export()
            if note:
                ctx.notes.append(f"export: {note}")

        await ctx.step("export", body)

    @staticmethod
    def _final_status(ctx: StepRunner) -> RunStatus:
        if ctx.budget_stopped:
            return "budget_stopped"
        if ctx.failures or ctx.ai_stop:
            return "partial"
        return "succeeded"

    def _close(self, run: Run, ctx: StepRunner, status: RunStatus, note: str | None) -> RunStatus:
        svc, now = self.svc, self.svc.clock.now()
        usage = svc.budget.usage(run.id) if svc.budget is not None else None
        current = self.store.get_run(run.id)
        if ctx.prices:
            ctx.notes.insert(0, "AI usage based on " + " and ".join(sorted(ctx.prices)))
        notes = "; ".join(x for x in [note, *ctx.notes, *ctx.failures[:5]] if x) or None
        self.store.finish_run(
            run.id, status, now, skipped=ctx.failures[:50],
            tokens_in=usage.tokens_in if usage else 0, tokens_out=usage.tokens_out if usage else 0,
            est_cost_usd=usage.est_cost_usd if usage else 0.0,
            apollo_credits=current.apollo_credits if current else 0, notes=notes)
        if run.trigger == "schedule":
            self.store.set_last_run(now)
        svc.events.emit(SseRunFinished(type="run_finished", run_id=run.id, status=status))
        log.info("run finished", extra={"run_id": run.id, "status": status})
        return status
