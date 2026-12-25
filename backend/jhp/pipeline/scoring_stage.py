"""Runbook step 6 (score) and select_top: triage, then evaluate, then pick the jobs to prepare."""
from __future__ import annotations

from contracts.models import Profile
from jhp.pipeline.steps import Skip, StepRunner

PENDING_OPEN = ("pending", "running", "failed")
EXHAUSTED_BATCH = 200


def _plan(ctx: StepRunner, name: str, cap: int, candidates: list[str]) -> list[str]:
    """Persist the worklist once so a resumed run never grows past the per-run cap or re-selects."""
    existing = {s.job_id for s in ctx.store.steps_for_run(ctx.run.id) if s.name == name}
    room = max(0, cap - len(existing))
    fresh = [j for j in candidates if j not in existing][:room]
    ctx.store.add_pending_steps(ctx.run.id, name, fresh, "job")
    return fresh


async def _work_jobs(ctx: StepRunner, name: str, action, count_key: str) -> None:
    for state in ctx.store.open_steps(ctx.run.id, name):
        if state.exhausted:
            continue
        job_id = state.job_id
        result = await ctx.step(name, lambda job_id=job_id: action(job_id), job_id=job_id, kind="job", ai=True)
        if result.status == "succeeded":
            ctx.store.add_counts(ctx.run.id, {count_key: 1})


def _park(ctx: StepRunner, job_id: str, what: str) -> None:
    """Visible, not silent: a job that will never be tried again leaves the queue with the reason in its history. The
    user can still mark it Applied or Skipped; no route puts it back in the scoring queue."""
    ctx.svc.jobs.set_status(job_id, "Below threshold", "system", f"{what} failed repeatedly: the posting could not be scored")
    ctx.notes.append(f"{what} gave up on {job_id}")


async def triage(ctx: StepRunner, profile: Profile) -> None:
    cap = profile.max_score_per_run

    def plan():
        for job_id in ctx.svc.reads.jobs_triage_exhausted(EXHAUSTED_BATCH):
            _park(ctx, job_id, "triage")
        _plan(ctx, "triage", cap, ctx.svc.reads.jobs_needing_scoring(cap, ctx.svc.clock.now()))

    await ctx.step("triage_plan", plan)
    await _work_jobs(ctx, "triage", ctx.svc.scorer.triage, "triaged")


async def evaluate(ctx: StepRunner, profile: Profile) -> None:
    cap = profile.max_score_per_run

    def plan():
        for job_id in ctx.svc.reads.jobs_evaluation_exhausted(EXHAUSTED_BATCH):
            _park(ctx, job_id, "evaluation")
        triaged = [s.job_id for s in ctx.store.steps_for_run(ctx.run.id) if s.name == "triage" and s.status == "succeeded"]
        queued = [j for j in triaged if ctx.svc.reads.job_status(j) == "Queued"]
        # Also Queued jobs from earlier runs that never got an evaluation (it failed, or the run stopped first).
        leftovers = ctx.svc.reads.jobs_needing_evaluation(cap, ctx.svc.clock.now())
        _plan(ctx, "evaluate", cap, [*queued, *(j for j in leftovers if j not in queued)])

    await ctx.step("evaluate_plan", plan)
    await _work_jobs(ctx, "evaluate", ctx.svc.scorer.evaluate, "evaluated")


async def select_top(ctx: StepRunner, profile: Profile) -> None:
    cap = profile.max_prepare_per_run

    def body():
        if cap <= 0:
            return Skip("prepare_cap_zero")
        picked = [j for j in ctx.svc.scorer.select_top(cap) if ctx.svc.reads.job_status(j) == "Queued"]
        chosen = _plan(ctx, "prepare", cap, picked)
        ctx.store.add_counts(ctx.run.id, {"qualified": len(chosen)})
        return None

    await ctx.step("select_top", body)
