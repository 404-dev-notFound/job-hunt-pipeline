"""Between ingest and triage: give jobs whose posting came without a text its description, politely and bounded.

Every job on the list gets one `describe` row in run_steps per run: `succeeded` (it has a description now) or `skipped`
with the reason code. Those rows are also the retry counter (see SqlPipelineReads.jobs_needing_description): an unreadable
page is tried again in later runs with growing waits, then left for the user, who can paste the text.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import timedelta

from jhp.domain.description import explain, needs_description_summary
from jhp.pipeline.ports import DescribeOutcome
from jhp.pipeline.steps import Skip, StepRunner

log = logging.getLogger("jhp.pipeline")
STEP = "describe"
MAX_PER_RUN = 60
MAX_PER_HOST = 15
TIME_BUDGET = timedelta(minutes=5)
RESCORE_BATCH = 500
RESCORE_NOTE = "it was scored without a job description: the score is taken back"


def _plan(ctx: StepRunner) -> None:
    svc = ctx.svc
    unjudged = svc.reads.jobs_scored_without_description(RESCORE_BATCH)
    for job_id in unjudged:
        svc.jobs.set_status(job_id, "Needs scoring", "system", RESCORE_NOTE)
    if unjudged:
        ctx.notes.append(f"{len(unjudged)} job(s) had been scored without a description and are scored again")
    if svc.describer is None:
        return
    svc.describer.adopt_pasted()
    per_host: Counter[str] = Counter()
    chosen: list[str] = []
    for target in svc.reads.jobs_needing_description(svc.clock.now()):
        if len(chosen) >= MAX_PER_RUN:
            break
        if per_host[target.host] < MAX_PER_HOST:
            per_host[target.host] += 1
            chosen.append(target.job_id)
    ctx.store.add_pending_steps(ctx.run.id, STEP, chosen, "job")


def _show_reason(ctx: StepRunner, job_id: str, reason: str) -> None:
    """A job triaged on its title keeps that score; the summary says what is missing. One never triaged gets both from triage."""
    score = ctx.svc.reads.triage_scores([job_id]).get(job_id)
    if score is not None:
        ctx.svc.jobs.set_score(job_id, score, needs_description_summary(reason), None)


async def describe(ctx: StepRunner) -> None:
    await ctx.step("describe_plan", lambda: _plan(ctx))
    describer = ctx.svc.describer
    if describer is None:
        return
    started = ctx.svc.clock.now()
    outcomes: list[DescribeOutcome] = []

    def one(job_id: str):
        outcome = describer.describe(job_id)
        outcomes.append(outcome)
        if outcome.status == "described":
            return outcome
        if outcome.status == "unavailable":
            _show_reason(ctx, job_id, outcome.reason or "")
        return Skip(outcome.reason or outcome.status)

    for state in ctx.store.open_steps(ctx.run.id, STEP):
        if state.exhausted:
            continue
        if ctx.svc.clock.now() - started > TIME_BUDGET:
            ctx.notes.append("descriptions: time limit reached, the rest is read in the next run")
            break
        await ctx.step(STEP, lambda job_id=state.job_id: one(job_id), job_id=state.job_id, kind="job")
        if outcomes and outcomes[-1].status == "scanner_down":
            ctx.notes.append("descriptions: the scanner did not answer, tried again in the next run")
            break
    _report(ctx, outcomes)


def _report(ctx: StepRunner, outcomes: list[DescribeOutcome]) -> None:
    read = sum(o.status == "described" for o in outcomes)
    missing = Counter(explain(o.reason) for o in outcomes if o.status == "unavailable")
    if not read and not missing:
        return
    ctx.store.add_counts(ctx.run.id, {"described": read, "description_unavailable": sum(missing.values())})
    why = f" ({', '.join(f'{text}: {n}' for text, n in missing.most_common(3))})" if missing else ""
    ctx.notes.append(f"descriptions: {read} read, {sum(missing.values())} not available{why}")
