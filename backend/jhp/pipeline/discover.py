"""Runbook steps 1-5: read user edits, scan, alerts, ingest, refilter, liveness. Every stage is non-fatal."""
from __future__ import annotations

import logging
from collections import Counter
from datetime import timedelta

from contracts.models import IngestResult
from jhp.pipeline.steps import Skip, StepRunner

log = logging.getLogger("jhp.pipeline")
MAX_ALERT_POSTINGS = 200
INGEST_BATCH = 100
INGEST_TIME_BUDGET = timedelta(minutes=10)  # about 13 ms a posting: far more than one scan delivers


def _count(results: list[IngestResult]) -> dict[str, int]:
    tally = Counter(r.status for r in results)
    return {"new": tally["new"], "merged": tally["merged"], "duplicate": tally["duplicate"], "rejected": tally["rejected"]}


async def read_user_edits(ctx: StepRunner) -> None:
    # The database is the single source of truth (the old workbook sync is gone): user-owned statuses are
    # never touched by any later step because every status write goes through JobsRepo.set_status.
    await ctx.step("read_user_edits", lambda: Skip("db_is_source_of_truth"))


async def scan(ctx: StepRunner) -> None:
    stage = ctx.svc.scan
    if stage is None:
        await ctx.step("scan", lambda: Skip("not_configured"))
        return

    def body():
        summary = stage.run(ctx.run.id)
        ctx.store.add_counts(ctx.run.id, {"scanned": summary.postings, "scan_skipped_lines": summary.skipped_lines,
                                          "lookback_days": getattr(stage, "since_days", 0)})
        if summary.sources_failed:
            ctx.notes.append(f"scan: {summary.sources_failed} source(s) failed")
        ctx.notes.extend(summary.notes[:5])
        return summary

    await ctx.step("scan", body)


async def alerts(ctx: StepRunner) -> None:
    source = ctx.svc.alerts
    if source is None:
        await ctx.step("alerts", lambda: Skip("not_configured"))
        return

    def body():
        postings = source.poll()[:MAX_ALERT_POSTINGS]
        results: list[IngestResult] = []
        errors = 0
        for posting in postings:
            try:
                results.append(ctx.svc.ingest.ingest(posting))
            except Exception:
                errors += 1
                log.exception("alert posting ingest failed")
        ctx.store.add_counts(ctx.run.id, {"alerts": len(postings), "alert_errors": errors, **_count(results),
                                          **getattr(source, "last_counts", {})})
        if errors:
            ctx.notes.append(f"alerts: {errors} posting(s) could not be ingested")

    await ctx.step("alerts", body)


async def ingest(ctx: StepRunner) -> None:
    def body():
        """Work until the inbox is empty: filters are free, and what is left behind would delay the sources scanned last."""
        results: list[IngestResult] = []
        started = ctx.svc.clock.now()
        while ctx.svc.clock.now() - started <= INGEST_TIME_BUDGET:
            batch = ctx.svc.ingest.process_inbox(INGEST_BATCH)
            results.extend(batch)
            if not batch and not ctx.svc.reads.inbox_left(untried_only=True):
                break  # a batch in which every row failed is not the end while others have not been tried
        left = ctx.svc.reads.inbox_left()
        ctx.store.add_counts(ctx.run.id, {**_count(results), "inbox_left": left})
        if left:
            ctx.notes.append(f"inbox left: {left} (continued in the next run)")

    await ctx.step("ingest", body)


async def refilter(ctx: StepRunner) -> None:
    stage = ctx.svc.refilter
    if stage is None:
        await ctx.step("refilter", lambda: Skip("not_configured"))
        return

    def body():
        report = stage.run()
        if report.status in ("unchanged", "no_titles", "busy"):
            return Skip(f"profile_{report.status}")
        ctx.store.add_counts(ctx.run.id, {"refiltered": report.checked, "refilter_new": report.new, "refilter_errors": report.failed,
                                          "new": report.new, "merged": report.merged})
        rest = {"continued": " (the rest follows in the next run)", "retry": f" ({report.failed} failed, tried again in the next run)"}
        ctx.notes.append(f"profile changed: refiltered {report.checked}, new {report.new}{rest.get(report.status, '')}")
        return report

    await ctx.step("refilter", body)


async def liveness(ctx: StepRunner) -> None:
    stage = ctx.svc.liveness
    if stage is None:
        await ctx.step("liveness_sweep", lambda: Skip("not_configured"))
        return

    def body():
        ctx.store.add_counts(ctx.run.id, {"liveness_checked": stage.sweep(ctx.run.id)})

    await ctx.step("liveness_sweep", body)


async def discover(ctx: StepRunner) -> None:
    await read_user_edits(ctx)
    await scan(ctx)
    await alerts(ctx)
    await ingest(ctx)
    await refilter(ctx)
    await liveness(ctx)


