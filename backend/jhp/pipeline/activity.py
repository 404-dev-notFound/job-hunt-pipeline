"""Read side of the Activity page: a run with its stages, sources, filter reasons and AI use (SELECTs only)."""
from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, and_, case, func, not_, select, true

from contracts import tables
from contracts.api_models import (
    RunAiUsage,
    RunDetail,
    RunModelUsage,
    RunNetworkHost,
    RunRejectReason,
    RunSourceResult,
    RunStage,
    RunSummary,
)
from contracts.models import Run
from jhp.db.engine import read_connection
from jhp.llm.attempts import ATTEMPT_MARK
from jhp.pipeline.activity_text import (
    HIDDEN_STEPS,
    STAGES,
    ScanTotals,
    StageDef,
    message_for,
    reason_label,
    stage_result,
    summarize,
)
from jhp.pipeline.clock import from_iso
from jhp.pipeline.store import ACTIVE_STATUSES, RUN_LEVEL, RunStore

MAX_SOURCES = 1000
MAX_HOSTS = 500
OPEN_STEPS = ("pending", "running")


def seconds_between(start: datetime | None, end: datetime | None) -> int | None:
    return max(0, int((end - start).total_seconds())) if start and end else None


def _duration(run: Run, now: datetime) -> int | None:
    return seconds_between(run.started_at, now if run.status == "running" else run.finished_at)


class RunActivity:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.runs = RunStore(engine)

    # ------------------------------------------------------------------ the list
    def list(self, limit: int, offset: int, now: datetime) -> list[RunSummary]:
        runs = self.runs.list_runs(limit, offset)
        with read_connection(self.engine) as conn:
            totals = _scan_totals(conn, [run.id for run in runs])
        return [RunSummary(**run.model_dump(), duration_s=_duration(run, now), summary=summarize(run, totals.get(run.id))) for run in runs]

    # ------------------------------------------------------------------ one run
    def detail(self, run_id: int, now: datetime) -> RunDetail | None:
        run = self.runs.get_run(run_id)
        if run is None:
            return None
        active = run.status in ACTIVE_STATUSES
        stages = build_stages(self.runs.steps_for_run(run_id), run, now) if run.status != "queued" else []
        with read_connection(self.engine) as conn:
            scan = _scan_totals(conn, [run_id]).get(run_id)
            sources = _sources(conn, run_id)
            filtered, reasons = _reject_reasons(conn, run_id, run)
            usage = _ai_usage(conn, run_id)
        current = next((stage.label for stage in stages if stage.status == "running"), None)
        return RunDetail(
            **run.model_dump(), duration_s=_duration(run, now), summary=summarize(run, scan, reasons, current), active=active,
            stages=stages, sources_total=scan.sources_total if scan else 0, sources=sources, filtered_out=filtered,
            reject_reasons=reasons, ai=usage)

    def network(self, run_id: int, now: datetime) -> list[RunNetworkHost] | None:
        """Outside connections between the start and the end of the run, per host. None when there is no such run."""
        run = self.runs.get_run(run_id)
        if run is None:
            return None
        if run.started_at is None:
            return []
        n = tables.network_log
        with read_connection(self.engine) as conn:
            rows = conn.execute(
                select(n.c.component, n.c.host, n.c.purpose, func.count().label("requests"),
                       func.sum(case((_request_failed(n.c.status), 1), else_=0)).label("failed"),
                       func.coalesce(func.sum(n.c.bytes), 0).label("bytes"), func.max(n.c.ts).label("last_at"))
                .where(_within(n.c.ts, run.started_at, run.finished_at or now))
                .group_by(n.c.component, n.c.host, n.c.purpose).order_by(func.count().desc(), n.c.host).limit(MAX_HOSTS)).all()
        found = []
        for row in rows:
            try:
                found.append(RunNetworkHost(**{**row._mapping, "last_at": from_iso(row.last_at)}))
            except ValueError:
                continue  # a row that cannot be shown as host-only is skipped, never echoed
        return found


def _request_failed(status):
    """network_log.status is an HTTP status or a short word for a request that got no answer. A 404 is not counted: nearly all of
    them are sites without a robots.txt, and a board that is gone shows up in the list of sources."""
    answered = func.coalesce(status, "").op("GLOB", is_comparison=True)("[123][0-9][0-9]")
    return and_(func.coalesce(status, "").not_in(("ok", "", "404")), not_(answered))


def _within(column, start: datetime, end: datetime):
    """Timestamps are UTC ISO text, some ending in Z and some in +00:00: compare the common part, whole seconds."""
    first, after = (moment.strftime("%Y-%m-%dT%H:%M:%S") for moment in (start, end + timedelta(seconds=1)))
    return and_(column >= first, column < after)


# ---------------------------------------------------------------------- stages

def build_stages(rows: Sequence[Any], run: Run, now: datetime) -> list[RunStage]:
    """The stages in order. While the run is active the ones still to come are listed as pending; afterwards a stage that
    was never reached is left out. Steps this version does not know are shown under their own name."""
    active = run.status in ACTIVE_STATUSES
    by_step: dict[str, list[Any]] = {}
    for row in rows:
        by_step.setdefault(row.name, []).append(row)
    known = {step for stage in STAGES for step in stage.steps} | HIDDEN_STEPS
    others = tuple(StageDef(name[:40], name.replace("_", " ").capitalize()[:80], (name,)) for name in by_step if name not in known)
    stages = []
    for stage in (*STAGES, *others):
        found = [row for step in stage.steps for row in by_step.get(step, [])]
        if found:
            stages.append(_stage(stage, found, run, active, now))
        elif active:
            stages.append(RunStage(name=stage.name, label=stage.label, status="pending"))
    return stages


def _stage(stage: StageDef, rows: list[Any], run: Run, active: bool, now: datetime) -> RunStage:
    status = _stage_status(rows, active)
    jobs = {row.job_id for row in rows if row.job_id != RUN_LEVEL}
    unfinished = {row.job_id for row in rows if row.status in OPEN_STEPS}
    failed = {row.job_id for row in rows if row.status in ("failed", "budget_stopped")}
    started = min((from_iso(row.started_at) for row in rows if row.started_at), default=None)
    finished = None if status in OPEN_STEPS else max((from_iso(row.finished_at) for row in rows if row.finished_at), default=None)
    code, detail = _trouble(rows, status, active)
    message = message_for(code, failed=status != "skipped") or (stage_result(stage.name, run.counts) if status == "succeeded" else None)
    return RunStage(
        name=stage.name, label=stage.label, status=status, started_at=started, finished_at=finished,
        duration_s=seconds_between(started, now if status == "running" else finished), message=message,
        error_code=code if status != "skipped" else None, error_detail=detail,
        jobs_total=len(jobs) if jobs else None, jobs_done=len(jobs - unfinished) if jobs else None,
        jobs_failed=len(jobs & failed) if jobs else None)


def _stage_status(rows: list[Any], active: bool) -> str:
    states = {row.status for row in rows}
    run_level = {row.status for row in rows if row.job_id == RUN_LEVEL}
    if active and states & set(OPEN_STEPS):
        return "running" if states != {"pending"} else "pending"
    if "budget_stopped" in states:
        return "budget_stopped"
    if "failed" in run_level or "running" in run_level or states <= {"failed", *OPEN_STEPS}:
        return "failed"
    if states & {"failed", *OPEN_STEPS}:
        return "partial"
    return "skipped" if states == {"skipped"} else "succeeded"


def _trouble(rows: list[Any], status: str, active: bool) -> tuple[str | None, str | None]:
    """(code, detail) of the most common problem of a stage, or the reason it was skipped."""
    if status == "skipped":
        return rows[0].error_code, None
    bad = [row for row in rows if row.status in ("failed", "budget_stopped")]
    if not bad:
        interrupted = not active and any(row.status in OPEN_STEPS for row in rows)
        return ("interrupted" if interrupted else None), None
    codes = [row.error_code or "unknown" for row in bad]
    code = max(codes, key=codes.count)
    return code[:60], next((row.error_detail for row in bad if (row.error_code or "unknown") == code and row.error_detail), None)


# ---------------------------------------------------------------------- the scan

def _scan_totals(conn: Connection, run_ids: list[int]) -> dict[int, ScanTotals]:
    c = tables.scan_cycles
    rows = conn.execute(select(c).where(c.c.run_id.in_(run_ids)).order_by(c.c.id)).all()
    return {row.run_id: ScanTotals(row.sources_total or 0, row.sources_ok or 0, len(json.loads(row.sources_failed or "[]")),
                                   row.postings_new or 0) for row in rows}  # the latest scan of a resumed run wins


def _sources(conn: Connection, run_id: int) -> list[RunSourceResult]:
    r, c = tables.scan_source_results, tables.scan_cycles
    latest = select(func.max(c.c.id)).where(c.c.run_id == run_id).scalar_subquery()
    rows = conn.execute(select(r).where(r.c.scan_cycle_id == latest).order_by(r.c.source_name, r.c.id).limit(MAX_SOURCES)).all()
    return [RunSourceResult(
        source_id=row.source_id, name=row.source_name, provider=row.provider, status=row.status, postings_found=row.postings_found,
        postings_recent=row.postings_recent, postings_new=row.postings_new, pages_read=row.pages_read, truncated=bool(row.truncated),
        truncation_reason=row.truncation_reason, error_code=row.error_code,
        http_status=row.http_status, duration_ms=row.duration_ms, at=from_iso(row.at)) for row in rows]


def _reject_reasons(conn: Connection, run_id: int, run: Run) -> tuple[int, list[RunRejectReason]]:
    """Why the postings this run took from the inbox were rejected: the reasons ingest stored with each of them. The inbox does
    not name the run, so the time of the run's ingest step tells which ones are its own."""
    s, i = tables.run_steps, tables.inbox
    step = conn.execute(select(s).where(s.c.run_id == run_id, s.c.name == "ingest", s.c.job_id == RUN_LEVEL)).first()
    if step is None or step.started_at is None:
        return 0, []
    # A resumed step keeps only its last start: go back to the start of the run, or the first attempt would be missing.
    start = from_iso(step.started_at) if (step.attempts or 1) == 1 or run.started_at is None else run.started_at
    end = from_iso(step.finished_at) or run.finished_at
    mine = [func.json_extract(i.c.result, "$.status") == "rejected",
            _within(i.c.processed_at, start, end) if end else i.c.processed_at >= start.strftime("%Y-%m-%dT%H:%M:%S")]
    total = conn.execute(select(func.count()).select_from(i).where(*mine)).scalar_one()
    each = func.json_each(i.c.result, "$.reasons").table_valued("value", name="reason")
    rows = conn.execute(select(each.c.value, func.count().label("n")).select_from(i).join(each, true()).where(*mine)
                        .group_by(each.c.value).order_by(func.count().desc(), each.c.value).limit(20)).all()
    return total, [RunRejectReason(code=str(row.value)[:60], label=reason_label(str(row.value)), count=row.n) for row in rows]


# ---------------------------------------------------------------------- AI

def _ai_usage(conn: Connection, run_id: int) -> RunAiUsage:
    """Tokens and cost per model. Some providers get a zero-token `:attempt` row per call as well (daily limits): those rows
    count calls, including the ones that failed, so the larger of the two numbers is the number of calls."""
    u, s = tables.ai_usage, tables.run_steps
    attempt = u.c.model.like(f"%{ATTEMPT_MARK}")
    model = func.replace(u.c.model, ATTEMPT_MARK, "")
    rows = conn.execute(
        select(u.c.provider, model.label("model"), u.c.tier, func.sum(case((attempt, 1), else_=0)).label("attempts"),
               func.sum(case((attempt, 0), else_=1)).label("answers"), func.coalesce(func.sum(u.c.tokens_in), 0).label("tokens_in"),
               func.coalesce(func.sum(u.c.tokens_out), 0).label("tokens_out"), func.coalesce(func.sum(u.c.est_cost_usd), 0.0).label("usd"))
        .select_from(u.join(s, s.c.id == u.c.run_step_id)).where(s.c.run_id == run_id)
        .group_by(u.c.provider, model, u.c.tier).order_by(u.c.tier, model)).all()
    per_model = [RunModelUsage(provider=row.provider or "", model=row.model or "", tier=row.tier, calls=max(row.attempts, row.answers),
                               tokens_in=row.tokens_in, tokens_out=row.tokens_out, est_cost_usd=row.usd) for row in rows]
    return RunAiUsage(
        calls=sum(m.calls for m in per_model), tokens_in=sum(m.tokens_in for m in per_model),
        tokens_out=sum(m.tokens_out for m in per_model), est_cost_usd=sum(m.est_cost_usd for m in per_model), models=per_model)
