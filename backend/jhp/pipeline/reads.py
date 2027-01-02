"""Read-only SQL adapter for PipelineReads. SELECTs only: every write goes through a repository port."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy import Engine, and_, case, exists, func, or_, select

from contracts import tables
from contracts.models import ScanSource
from jhp.domain.description import MIN_DESCRIPTION_CHARS
from jhp.llm.errors import PROVIDER_REJECTED, QUOTA_EXHAUSTED
from jhp.pipeline.clock import from_iso
from jhp.pipeline.ports import ContactView, DescribeTarget, DocView, JobView
from jhp.scoring.weights import RUBRIC_VERSION

MAX_SOURCES = 1000
# Failures that say nothing about the job itself (provider or budget trouble, a request the provider refuses) never count toward a bound. Everything else
# does, in two kinds. UNUSABLE: the model answered and the answer could not be used, so the posting is the likely cause.
# NO ANSWER: a timeout, or a step a crashed or cancelled run left `running`. The request may have been billed, but a slow
# provider looks exactly like that, so it gets more attempts and longer waits.
TRANSIENT_CODES = ("rate_limited", "overloaded", "network", "invalid_key", "no_credit", "budget_stopped", PROVIDER_REJECTED,
                   QUOTA_EXHAUSTED)
TIMEOUT_CODE = "timeout"
RUN_OVER = ("succeeded", "partial", "failed", "budget_stopped", "skipped_missed", "cancelled")
MAX_EVALUATE_FAILURES = 3  # unusable answers
MAX_FAILED_ATTEMPTS = 6  # both kinds together: what one job may cost
BACKOFF_BASE = timedelta(hours=1)
BACKOFF_CAP = timedelta(hours=24)
TIMEOUT_BACKOFF_BASE = timedelta(hours=4)
TIMEOUT_BACKOFF_CAP = timedelta(hours=48)
SCANNER_DOWN = "scanner_unreachable"  # a describe step that says nothing about the posting
MAX_DESCRIBE_ATTEMPTS = 5
DESCRIBE_BACKOFF_BASE = timedelta(hours=3)
DESCRIBE_BACKOFF_CAP = timedelta(hours=48)
MAX_DESCRIBE_CANDIDATES = 1000
RESCORED_STATUSES = ("Ready to review", "Queued", "Below threshold")  # never what the user has decided
CANDIDATE_FACTOR = 5  # look past jobs that are in backoff


@dataclass(frozen=True)
class Failures:
    unusable: int
    no_answer: int
    last: datetime | None

    @property
    def total(self) -> int:
        return self.unusable + self.no_answer


def _failure_kinds():
    """SQL conditions (unusable, no answer) on run_steps rows."""
    s, r = tables.run_steps, tables.runs
    crashed = and_(s.c.status == "running", exists().where(and_(r.c.id == s.c.run_id, r.c.status.in_(RUN_OVER))))
    unusable = and_(s.c.status == "failed", func.coalesce(s.c.error_code, "").not_in((*TRANSIENT_CODES, TIMEOUT_CODE)))
    return unusable, or_(and_(s.c.status == "failed", s.c.error_code == TIMEOUT_CODE), crashed)


def _exhausted(step_name: str, job_id_column):
    """SQL: the job has used up its attempts at `step_name` (checked in the query so dead jobs never fill the window)."""
    s = tables.run_steps
    unusable, no_answer = _failure_kinds()

    def count(kind):
        return select(func.count()).where(s.c.job_id == job_id_column, s.c.name == step_name, kind).scalar_subquery()

    return or_(count(unusable) >= MAX_EVALUATE_FAILURES, count(or_(unusable, no_answer)) >= MAX_FAILED_ATTEMPTS)


def _failures(conn, step_name: str, job_ids: list[str]) -> dict[str, Failures]:
    s = tables.run_steps
    unusable, no_answer = _failure_kinds()
    rows = conn.execute(
        select(s.c.job_id, func.sum(case((unusable, 1), else_=0)).label("unusable"), func.count().label("total"),
               func.max(func.coalesce(s.c.finished_at, s.c.started_at)).label("last"))
        .where(s.c.name == step_name, s.c.job_id.in_(job_ids), or_(unusable, no_answer)).group_by(s.c.job_id)).all()
    return {r.job_id: Failures(r.unusable, r.total - r.unusable, from_iso(r.last)) for r in rows}


def _has_failed(step_name: str, job_id_column):
    """SQL sort key: jobs without a failed attempt come first, so however many jobs wait in backoff, they cannot fill the
    candidate window and keep a fresh job from ever being planned."""
    s = tables.run_steps
    return exists().where(and_(s.c.job_id == job_id_column, s.c.name == step_name, s.c.status == "failed",
                               s.c.error_code.not_in(TRANSIENT_CODES)))


def _evaluated(job_id_column):
    """SQL: the job was evaluated after its latest triage. A job that is triaged again (its description arrived) is due for
    a new evaluation, also when the run that triaged it had no room left for it."""
    s, t = tables.run_steps, tables.run_steps.alias("latest_triage")
    triaged = (select(func.coalesce(func.max(t.c.id), 0))
               .where(t.c.job_id == job_id_column, t.c.name == "triage", t.c.status == "succeeded")
               .correlate(job_id_column.table).scalar_subquery())  # this job's triage: two levels down, SQLAlchemy does not see it
    return exists().where(and_(s.c.job_id == job_id_column, s.c.name == "evaluate", s.c.status == "succeeded", s.c.id > triaged))


def _short_text():
    return func.length(func.coalesce(tables.postings.c.description_text, "")) < MIN_DESCRIPTION_CHARS


def _without_description(job_posting_id):
    p = tables.postings
    return exists().where(and_(p.c.id == job_posting_id, _short_text()))


def _scored_by(scorer: str, job_id_column):
    s = tables.job_scores
    return exists().where(and_(s.c.job_id == job_id_column, s.c.scorer == scorer))


def _waits_for_text(j):
    """Hold title-only jobs until usable text arrives, even before the first paid call."""
    return _without_description(j.c.posting_id)


def _fresh_first(candidates: list[str], failed: dict[str, Failures], now: datetime) -> list[str]:
    """Jobs that are due, those with fewer failed attempts first (oldest first among equals): a poison posting cannot keep
    a good newer one out of the window."""
    due = [job_id for job_id in candidates if _due(failed.get(job_id), now)]
    return sorted(due, key=lambda job_id: failed[job_id].total if job_id in failed else 0)


def _backoff(count: int, base: timedelta, cap: timedelta) -> timedelta:
    return min(base * 2 ** (count - 1), cap) if count else timedelta(0)


def _due(failures: Failures | None, now: datetime) -> bool:
    if failures is None or failures.last is None:
        return True
    wait = max(_backoff(failures.unusable, BACKOFF_BASE, BACKOFF_CAP),
               _backoff(failures.no_answer, TIMEOUT_BACKOFF_BASE, TIMEOUT_BACKOFF_CAP))
    return now - failures.last >= wait


class SqlPipelineReads:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def inbox_left(self, untried_only: bool = False) -> int:
        t = tables.inbox
        with self.engine.connect() as conn:
            return conn.execute(select(func.count()).select_from(t).where(
                t.c.processed_at.is_(None), t.c.result.is_(None) if untried_only else True)).scalar_one()

    def jobs_needing_scoring(self, limit: int, now: datetime | None = None) -> list[str]:
        """Oldest first. A job whose triage failed waits (see `_due`) and is skipped for good once its attempts are used up
        (see `jobs_triage_exhausted`): poison postings never fill the window. `now=None`
        applies no backoff."""
        if limit <= 0:
            return []
        j = tables.jobs
        with self.engine.connect() as conn:
            candidates = [r.job_id for r in conn.execute(
                select(j.c.job_id).where(j.c.status == "Needs scoring", ~_exhausted("triage", j.c.job_id), ~_waits_for_text(j))
                .order_by(_has_failed("triage", j.c.job_id), j.c.created_at, j.c.job_id).limit(limit * CANDIDATE_FACTOR if now else limit)).all()]
            if not candidates or now is None:
                return candidates[:limit]
            failed = _failures(conn, "triage", candidates)
        return _fresh_first(candidates, failed, now)[:limit]

    def jobs_triage_exhausted(self, limit: int) -> list[str]:
        """`Needs scoring` jobs whose triage attempts are used up: the pipeline marks them visibly."""
        j = tables.jobs
        with self.engine.connect() as conn:
            rows = conn.execute(select(j.c.job_id).where(j.c.status == "Needs scoring", _exhausted("triage", j.c.job_id))
                                .order_by(j.c.created_at, j.c.job_id).limit(max(0, limit))).all()
        return [r.job_id for r in rows]

    def jobs_evaluation_exhausted(self, limit: int) -> list[str]:
        """`Queued` jobs that will never be evaluated again (attempts used up, never succeeded)."""
        j = tables.jobs
        with self.engine.connect() as conn:
            rows = conn.execute(select(j.c.job_id).where(j.c.status == "Queued", ~_evaluated(j.c.job_id), _exhausted("evaluate", j.c.job_id))
                                .order_by(j.c.created_at, j.c.job_id).limit(max(0, limit))).all()
        return [r.job_id for r in rows]

    def jobs_needing_evaluation(self, limit: int, now: datetime) -> list[str]:
        """Oldest first; a job whose evaluate failed k times waits (see `_due`) and is dropped when out of attempts."""
        if limit <= 0:
            return []
        j = tables.jobs
        with self.engine.connect() as conn:
            candidates = [r.job_id for r in conn.execute(
                select(j.c.job_id).where(j.c.status == "Queued", ~_without_description(j.c.posting_id),
                                         ~_evaluated(j.c.job_id), ~_exhausted("evaluate", j.c.job_id))
                .order_by(_has_failed("evaluate", j.c.job_id), j.c.created_at, j.c.job_id).limit(limit * CANDIDATE_FACTOR)).all()]
            if not candidates:
                return []
            failed = _failures(conn, "evaluate", candidates)
        return _fresh_first(candidates, failed, now)[:limit]

    def jobs_scored_by_older_rules(self, limit: int, now: datetime) -> list[str]:
        """Jobs whose latest evaluation was made under an earlier rubric: prepared ones first (the user is about to act on
        them), then queued ones, best score first. A new evaluation takes a job off this list, so it happens once."""
        if limit <= 0:
            return []
        j, s = tables.jobs, tables.job_scores
        latest = select(func.max(s.c.id)).where(s.c.scorer == "evaluate").group_by(s.c.job_id)
        order = case((j.c.status == "Ready to review", 0), (j.c.status == "Queued", 1), else_=2)
        with self.engine.connect() as conn:
            candidates = [r.job_id for r in conn.execute(
                select(j.c.job_id).select_from(j.join(s, s.c.job_id == j.c.job_id))
                .where(s.c.id.in_(latest), func.coalesce(s.c.rubric_version, "") != RUBRIC_VERSION, j.c.status.in_(RESCORED_STATUSES),
                       ~_without_description(j.c.posting_id), ~_exhausted("evaluate", j.c.job_id))
                .order_by(_has_failed("evaluate", j.c.job_id), order, s.c.score_5.desc(), j.c.job_id).limit(limit * CANDIDATE_FACTOR)).all()]
            if not candidates:
                return []
            failed = _failures(conn, "evaluate", candidates)
        return _fresh_first(candidates, failed, now)[:limit]

    def jobs_needing_description(self, now: datetime) -> list[DescribeTarget]:
        """Oldest first, like jobs_needing_scoring. The `describe` steps of earlier runs are the retry counter: a page that
        could not be read waits longer each time and is left to the user after MAX_DESCRIBE_ATTEMPTS."""
        j, p, s = tables.jobs, tables.postings, tables.run_steps
        tried = (select(s.c.job_id, func.count().label("times"), func.max(func.coalesce(s.c.finished_at, s.c.started_at)).label("last"))
                 .where(s.c.name == "describe", s.c.status.in_(("skipped", "failed")), func.coalesce(s.c.error_code, "") != SCANNER_DOWN)
                 .group_by(s.c.job_id).subquery())
        query = (select(j.c.job_id, p.c.url, tried.c.times, tried.c.last)
                 .select_from(j.join(p, p.c.id == j.c.posting_id).outerjoin(tried, tried.c.job_id == j.c.job_id))
                 .where(j.c.status == "Needs scoring", _short_text(), func.coalesce(tried.c.times, 0) < MAX_DESCRIBE_ATTEMPTS)
                 .order_by(j.c.created_at, j.c.job_id).limit(MAX_DESCRIBE_CANDIDATES))
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
        due = [r for r in rows if not r.times
               or now - (from_iso(r.last) or now) >= _backoff(r.times, DESCRIBE_BACKOFF_BASE, DESCRIBE_BACKOFF_CAP)]
        return [DescribeTarget(r.job_id, (urlsplit(r.url or "").hostname or "").lower()) for r in due]

    def jobs_scored_without_description(self, limit: int) -> list[str]:
        """`Queued` or `Below threshold` jobs without a usable description that an earlier version evaluated or queued on the
        title alone. Setting them back to `Needs scoring` takes them off this list, so it happens once. A job the filters
        rejected, or that has a description, is not on it."""
        j = tables.jobs
        judged = or_(j.c.status == "Queued", and_(j.c.status == "Below threshold", _scored_by("evaluate", j.c.job_id)))
        with self.engine.connect() as conn:
            rows = conn.execute(select(j.c.job_id).where(judged, _without_description(j.c.posting_id))
                                .order_by(j.c.created_at, j.c.job_id).limit(max(0, limit))).all()
        return [r.job_id for r in rows]

    def triage_scores(self, job_ids: list[str]) -> dict[str, float]:
        s = tables.job_scores
        with self.engine.connect() as conn:
            rows = conn.execute(select(s.c.job_id, s.c.triage_5).where(
                s.c.job_id.in_(job_ids), s.c.scorer == "triage", s.c.triage_5.is_not(None)).order_by(s.c.id)).all()
        return {r.job_id: r.triage_5 for r in rows}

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
