"""Runbook step 6 (score) and select_top: triage, then evaluate, then pick the jobs to prepare."""
from __future__ import annotations

import logging

from contracts.models import Profile
from jhp.domain.description import NO_DESCRIPTION_FOUND, DescriptionMissing
from jhp.pipeline.steps import Skip, StepRunner

log = logging.getLogger("jhp.pipeline")
TRIAGE_CALLS = 2  # a screened job is usually evaluated too
PREPARE_CALLS = 3  # the CV, the answers, one message
PENDING_OPEN = ("pending", "running", "failed")
EXHAUSTED_BATCH = 200


def _affordable(ctx: StepRunner, name: str, cap: int, calls_per_job: int) -> int:
    """`cap`, or fewer when the provider's daily requests would not be enough for it."""
    left = ctx.svc.daily_calls.remaining() if ctx.svc.daily_calls is not None else None
    if left is None or left // calls_per_job >= cap:
        return cap
    log.info("fewer jobs planned: the daily AI requests run out", extra={"step": name, "cap": cap, "requests_left": left})
    ctx.notes.append(f"{name}: at most {left // calls_per_job} jobs, because {left} AI requests are left today")
    return left // calls_per_job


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
        room, now = _affordable(ctx, "triage", cap, TRIAGE_CALLS), ctx.svc.clock.now()
        batch = getattr(ctx.svc.budget, "triage_batch_size", lambda: None)()
        if batch is not None and room:
            # A queued, fully described job gets the first reservation, including its repair allowance.
            if ctx.svc.reads.jobs_needing_evaluation(1, now):
                ctx.notes.append("Detailed scoring takes priority over new triage this run.")
                room = 0
            else:
                room = min(room, batch)
        # Their page has not been read yet (limits of the describe step): triaged next run, with the text.
        unread = {t.job_id for t in ctx.svc.reads.jobs_needing_description(now)} if ctx.svc.describer else set()
        _plan(ctx, "triage", room, [j for j in ctx.svc.reads.jobs_needing_scoring(room + len(unread), now) if j not in unread])

    await ctx.step("triage_plan", plan)

    async def screen(job_id: str):
        try:
            return await ctx.svc.scorer.triage(job_id)
        except DescriptionMissing:
            return Skip(NO_DESCRIPTION_FOUND)

    await _work_jobs(ctx, "triage", screen, "triaged")


async def evaluate(ctx: StepRunner, profile: Profile) -> None:
    cap = profile.max_score_per_run

    def plan():
        for job_id in ctx.svc.reads.jobs_evaluation_exhausted(EXHAUSTED_BATCH):
            _park(ctx, job_id, "evaluation")
        triaged = [s.job_id for s in ctx.store.steps_for_run(ctx.run.id) if s.name == "triage" and s.status == "succeeded"]
        queued = [j for j in triaged if ctx.svc.reads.job_status(j) == "Queued"]
        # Also Queued jobs from earlier runs that never got an evaluation (it failed, or the run stopped first).
        leftovers = ctx.svc.reads.jobs_needing_evaluation(cap, ctx.svc.clock.now())
        waiting = [*queued, *(j for j in leftovers if j not in queued)]
        room = _affordable(ctx, "evaluate", cap, 1)
        if room < min(cap, len(waiting)):  # not all of them today: the most promising first
            scores = ctx.svc.reads.triage_scores(waiting)
            waiting = sorted(waiting, key=lambda job_id: -scores.get(job_id, 0.0))
        # Scores made under earlier rules, each once. They get half of the run (rounded up) and whatever new jobs leave free:
        # behind a long backlog of new jobs they would otherwise never have their turn.
        old = [j for j in ctx.svc.reads.jobs_scored_by_older_rules(cap, ctx.svc.clock.now()) if j not in waiting]
        share = (room + 1) // 2
        planned = _plan(ctx, "evaluate", room, [*old[:share], *waiting, *old[share:]])
        if again := sum(j in old for j in planned):
            ctx.notes.append(f"{again} job(s) scored under earlier rules are scored again")

    await ctx.step("evaluate_plan", plan)

    async def judge(job_id: str):
        try:
            return await ctx.svc.scorer.evaluate(job_id)
        except DescriptionMissing:
            return Skip(NO_DESCRIPTION_FOUND)

    await _work_jobs(ctx, "evaluate", judge, "evaluated")


async def select_top(ctx: StepRunner, profile: Profile) -> None:
    cap = profile.max_prepare_per_run

    def body():
        if cap <= 0:
            return Skip("prepare_cap_zero")
        room = _affordable(ctx, "prepare", cap, PREPARE_CALLS)
        picked = [j for j in ctx.svc.scorer.select_top(room) if ctx.svc.reads.job_status(j) == "Queued"]
        chosen = _plan(ctx, "prepare", room, picked)
        ctx.store.add_counts(ctx.run.id, {"qualified": len(chosen)})
        return None

    await ctx.step("select_top", body)
