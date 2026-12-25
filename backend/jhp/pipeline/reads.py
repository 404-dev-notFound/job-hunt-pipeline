"""Read-only SQL adapter for PipelineReads. SELECTs only: every write goes through a repository port."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import Engine, and_, exists, func, or_, select

from contracts import tables
from contracts.models import ScanSource
from jhp.pipeline.clock import from_iso
from jhp.pipeline.ports import ContactView, DocView, JobView

MAX_SOURCES = 1000
# Failures that say nothing about the job itself (provider or budget trouble) never count toward the bound. A TIMEOUT does
# count: the request was sent and may have been billed, and the same posting will time out again. So does a step a crashed
# process left `running` (the run is over but the step never finished).
TRANSIENT_CODES = ("rate_limited", "overloaded", "network", "invalid_key", "no_credit", "budget_stopped")
RUN_OVER = ("succeeded", "partial", "failed", "budget_stopped", "skipped_missed", "cancelled")
MAX_EVALUATE_FAILURES = 3
BACKOFF_BASE = timedelta(hours=1)
BACKOFF_CAP = timedelta(hours=24)
CANDIDATE_FACTOR = 5  # look past jobs that are in backoff


def _counted(step_name: str):
    """SQL condition on run_steps rows that count as a failed attempt of `step_name` for their job."""
    s, r = tables.run_steps, tables.runs
    crashed = and_(s.c.status == "running", exists().where(and_(r.c.id == s.c.run_id, r.c.status.in_(RUN_OVER))))
    return and_(s.c.name == step_name, or_(and_(s.c.status == "failed", s.c.error_code.not_in(TRANSIENT_CODES)), crashed))


def _exhausted(step_name: str, job_id_column):
    """SQL: the job has used up its attempts at `step_name` (checked in the query so dead jobs never fill the window)."""
    s = tables.run_steps
    return select(func.count()).where(s.c.job_id == job_id_column, _counted(step_name)).scalar_subquery() >= MAX_EVALUATE_FAILURES


def _has_failed(step_name: str, job_id_column):
    """SQL sort key: jobs without a failed attempt come first, so however many jobs wait in backoff, they cannot fill the
    candidate window and keep a fresh job from ever being planned."""
    s = tables.run_steps
    return exists().where(and_(s.c.job_id == job_id_column, s.c.name == step_name, s.c.status == "failed",
                               s.c.error_code.not_in(TRANSIENT_CODES)))


def _evaluated(job_id_column):
    s = tables.run_steps
    return exists().where(and_(s.c.job_id == job_id_column, s.c.name == "evaluate", s.c.status == "succeeded"))


def _fresh_first(candidates: list[str], failed: dict, now: datetime) -> list[str]:
    """Jobs that are due, those with fewer failed attempts first (oldest first among equals): a poison posting cannot keep
    a good newer one out of the window."""
    due = [job_id for job_id in candidates if _due(failed.get(job_id), now)]
    return sorted(due, key=lambda job_id: failed.get(job_id, (0, None))[0])


def _due(failures: tuple[int, datetime | None] | None, now: datetime) -> bool:
    if failures is None:
        return True
    count, last = failures
    if count >= MAX_EVALUATE_FAILURES:
        return False
    wait = min(BACKOFF_BASE * 2 ** (count - 1), BACKOFF_CAP)
    return last is None or now - last >= wait


class SqlPipelineReads:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def jobs_needing_scoring(self, limit: int, now: datetime | None = None) -> list[str]:
        """Oldest first. A job whose triage failed k times (same counting as evaluate) waits 1h * 2^(k-1), capped at 24 h,
        and is skipped for good at 3 (see `jobs_triage_exhausted`): poison postings never fill the window. `now=None`
        applies no backoff."""
        if limit <= 0:
            return []
        j, s = tables.jobs, tables.run_steps
        with self.engine.connect() as conn:
            candidates = [r.job_id for r in conn.execute(
                select(j.c.job_id).where(j.c.status == "Needs scoring", ~_exhausted("triage", j.c.job_id))
                .order_by(_has_failed("triage", j.c.job_id), j.c.created_at, j.c.job_id).limit(limit * CANDIDATE_FACTOR if now else limit)).all()]
            if not candidates or now is None:
                return candidates[:limit]
            failed = {r.job_id: (r.n, from_iso(r.last)) for r in conn.execute(
                select(s.c.job_id, func.count().label("n"), func.max(func.coalesce(s.c.finished_at, s.c.started_at)).label("last"))
                .where(_counted("triage"), s.c.job_id.in_(candidates)).group_by(s.c.job_id)).all()}
        return _fresh_first(candidates, failed, now)[:limit]

    def jobs_triage_exhausted(self, limit: int) -> list[str]:
        """`Needs scoring` jobs whose triage has failed MAX_EVALUATE_FAILURES times: the pipeline marks them visibly."""
        j = tables.jobs
        with self.engine.connect() as conn:
            rows = conn.execute(select(j.c.job_id).where(j.c.status == "Needs scoring", _exhausted("triage", j.c.job_id))
                                .order_by(j.c.created_at, j.c.job_id).limit(max(0, limit))).all()
        return [r.job_id for r in rows]

    def jobs_evaluation_exhausted(self, limit: int) -> list[str]:
        """`Queued` jobs that will never be evaluated again (failed MAX_EVALUATE_FAILURES times, never succeeded)."""
        j = tables.jobs
        with self.engine.connect() as conn:
            rows = conn.execute(select(j.c.job_id).where(j.c.status == "Queued", ~_evaluated(j.c.job_id), _exhausted("evaluate", j.c.job_id))
                                .order_by(j.c.created_at, j.c.job_id).limit(max(0, limit))).all()
        return [r.job_id for r in rows]

    def jobs_needing_evaluation(self, limit: int, now: datetime) -> list[str]:
        """Oldest first; a job whose evaluate failed k times waits BACKOFF_BASE * 2^(k-1) (capped) and is dropped at 3."""
        if limit <= 0:
            return []
        j, s = tables.jobs, tables.run_steps
        with self.engine.connect() as conn:
            candidates = [r.job_id for r in conn.execute(
                select(j.c.job_id).where(j.c.status == "Queued", ~_evaluated(j.c.job_id), ~_exhausted("evaluate", j.c.job_id))
                .order_by(_has_failed("evaluate", j.c.job_id), j.c.created_at, j.c.job_id).limit(limit * CANDIDATE_FACTOR)).all()]
            if not candidates:
                return []
            failed = {r.job_id: (r.n, from_iso(r.last)) for r in conn.execute(
                select(s.c.job_id, func.count().label("n"), func.max(func.coalesce(s.c.finished_at, s.c.started_at)).label("last"))
                .where(_counted("evaluate"), s.c.job_id.in_(candidates)).group_by(s.c.job_id)).all()}
        return _fresh_first(candidates, failed, now)[:limit]

    def job_status(self, job_id: str) -> str | None:
        with self.engine.connect() as conn:
            return conn.execute(select(tables.jobs.c.status).where(tables.jobs.c.job_id == job_id)).scalar()

    def job_view(self, job_id: str) -> JobView | None:
        j = tables.jobs
        with self.engine.connect() as conn:
            row = conn.execute(select(j).where(j.c.job_id == job_id)).first()
        if row is None:
            return None
        return JobView(
            job_id=row.job_id, status=row.status, company=row.company or "", role=row.role or "",
            location=row.location, url=row.url, apply_url=row.apply_url, score_5=row.score_5,
            fit_summary=row.fit_summary, gaps=row.gaps, visa_note=row.visa_note, cv_flag=row.cv_flag,
            folder=row.folder, prepared_at=from_iso(row.prepared_at))

    def contacts(self, job_id: str) -> list[ContactView]:
        c = tables.contacts
        with self.engine.connect() as conn:
            rows = conn.execute(select(c).where(c.c.job_id == job_id).order_by(c.c.id)).all()
        return [ContactView(r.id, r.name, r.title, r.email, r.linkedin_url, r.email_subject, r.email_body,
                            r.credit_used or 0) for r in rows]

    def documents(self, job_id: str) -> list[DocView]:
        d = tables.documents
        with self.engine.connect() as conn:
            rows = conn.execute(select(d).where(d.c.job_id == job_id).order_by(d.c.id)).all()
        return [DocView(r.id, r.kind, r.path, r.sha256) for r in rows]

    def scan_sources(self) -> list[ScanSource]:
        s = tables.sources
        with self.engine.connect() as conn:
            rows = conn.execute(select(s).where(s.c.enabled == 1, s.c.retired == 0, s.c.provider.is_not(None))
                                .order_by(s.c.tier, s.c.id).limit(MAX_SOURCES)).all()
        found: list[ScanSource] = []
        for row in rows:
            try:
                entry = json.loads(row.config or "{}").get("entry", {})
                found.append(ScanSource(source_id=row.id, provider=row.provider, entry=entry))
            except (ValidationError, ValueError, AttributeError):
                continue  # a source with a malformed config is skipped; WP2's health view reports it
        return found
