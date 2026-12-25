"""JobsRepo over jobs, job_url_keys, job_sources and status_events (contracts.ports.JobsRepo).

Ports `backend/store.py` semantics: statuses in USER_OWNED are never changed by anything but the
user, a merge only fills empty fields, and every status change appends a status_events row in
the same transaction. Derived from the legacy tracker store of this project (same author).
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection, Engine, and_, exists, func, insert, or_, select, update

from contracts import tables
from contracts.api_models import MAX_PAGE_LIMIT, JobsPage, StatusEvent
from contracts.models import USER_OWNED, HttpsUrl, IngestResult, Job, JobPatch, JobStatus
from contracts.ports import JobUpsert, StatusSource
from jhp.core.sandbox import SandboxError, clean_relative
from jhp.db._time import parse_ts, to_text, utc_now
from jhp.db.engine import read_connection, write_transaction
from jhp.db.errors import NotFoundError
from jhp.domain.url_key import canonical_job_key

J = tables.jobs
_URL = TypeAdapter(HttpsUrl)
_JOB_NUMBER = re.compile(r"^J-(\d+)$")
_FILLABLE = ("location", "city_key", "work_mode", "apply_url", "listing_key")
MAX_CV_FLAG = 40
MAX_LOOKUP_KEYS = 50
MAX_COMPANY_JOBS = 200


def _url_or_none(value: str | None) -> str | None:
    """Stored URLs that are not https (legacy imports) are hidden from the API model instead of failing it."""
    if not value:
        return None
    try:
        return _URL.validate_python(value)
    except ValidationError:
        return None


def _identity(url: str | None) -> str:
    """The posting's canonical identity; '' (never equal to anything) when there is none or the URL is malformed."""
    try:
        return canonical_job_key(url) if url else ""
    except ValueError:
        return ""


def _mergeable_fields(job: JobUpsert, known_url: str | None) -> frozenset[str]:
    """Defence in depth behind WP3's ingest: a page that is not the job's own posting may add a sighting, but cannot
    redirect the apply link or write the location. Hosts are not enough (every employer on a board shares one). The one
    exception is an apply link that points at the job's own posting (an aggregator listing linking the real page)."""
    own = _identity(known_url)
    if own and _identity(job.url) == own:
        return frozenset(_FILLABLE)
    if own and _identity(job.apply_url) == own:
        return frozenset({"listing_key", "apply_url"})
    return frozenset({"listing_key"})


def _date_or_none(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def row_to_job(row) -> Job:
    return Job(
        job_id=row.job_id, status=row.status, company=row.company, role=row.role, location=row.location,
        work_mode=row.work_mode, url=_url_or_none(row.url), apply_url=_url_or_none(row.apply_url), origin=row.origin,
        score_5=row.score_5, fit_summary=row.fit_summary, cv_flag=row.cv_flag, reviewed_at=parse_ts(row.reviewed_at),
        applied_at=parse_ts(row.applied_at), follow_up_due=_date_or_none(row.follow_up_due),
        notes=row.notes, created_at=parse_ts(row.created_at),
    )


class SqlJobsRepo:
    def __init__(self, engine: Engine, now=utc_now) -> None:
        self._engine = engine
        self._now = now

    # ---------------------------------------------------------------- reads
    def get(self, job_id: str) -> Job | None:
        with read_connection(self._engine) as conn:
            row = conn.execute(select(J).where(J.c.job_id == job_id)).first()
        return row_to_job(row) if row else None

    def find_by_url_keys(self, url_keys: Sequence[str]) -> dict[str, Job]:
        keys = list(dict.fromkeys(url_keys))
        if len(keys) > MAX_LOOKUP_KEYS:
            raise ValueError(f"at most {MAX_LOOKUP_KEYS} url keys per lookup")
        if not keys:
            return {}
        with read_connection(self._engine) as conn:
            rows = conn.execute(
                select(tables.job_url_keys.c.url_key, J)
                .join(J, J.c.job_id == tables.job_url_keys.c.job_id)
                .where(tables.job_url_keys.c.url_key.in_(keys))).all()
        return {row.url_key: row_to_job(row) for row in rows}

    def jobs_for_company(self, company_key: str, limit: int = 100) -> list[Job]:
        if not 1 <= limit <= MAX_COMPANY_JOBS:
            raise ValueError(f"limit must be between 1 and {MAX_COMPANY_JOBS}")
        if not company_key:
            return []
        with read_connection(self._engine) as conn:
            rows = conn.execute(select(J).where(J.c.company_key == company_key)
                                .order_by(J.c.created_at.desc(), J.c.job_id.desc()).limit(limit)).all()
        return [row_to_job(row) for row in rows]

    def list_jobs(self, *, status: str | None = None, min_score: float | None = None, q: str | None = None,
                  source: str | None = None, page: int = 1, limit: int = 50) -> JobsPage:
        limit = max(1, min(limit, MAX_PAGE_LIMIT))
        conditions = []
        if status:
            conditions.append(J.c.status == status)
        if min_score is not None:
            conditions.append(J.c.score_5 >= min_score)
        if q:
            conditions.append(or_(*(col.contains(q, autoescape=True) for col in (J.c.company, J.c.role, J.c.location, J.c.notes))))
        if source:
            sighting = exists().where(and_(tables.job_sources.c.job_id == J.c.job_id, tables.job_sources.c.label == source))
            conditions.append(or_(J.c.origin == source, sighting))
        where = and_(*conditions) if conditions else None
        stmt = select(J).order_by(J.c.created_at.desc(), J.c.job_id.desc()).limit(limit).offset((max(page, 1) - 1) * limit)
        count = select(func.count()).select_from(J)
        if where is not None:
            stmt, count = stmt.where(where), count.where(where)
        with read_connection(self._engine) as conn:
            rows = conn.execute(stmt).all()
            total = conn.execute(count).scalar_one()
        return JobsPage(items=[row_to_job(r) for r in rows], total=total, page=max(page, 1), limit=limit)

    def events(self, job_id: str) -> list[StatusEvent]:
        with read_connection(self._engine) as conn:
            if conn.execute(select(J.c.job_id).where(J.c.job_id == job_id)).first() is None:
                raise NotFoundError(job_id)
            rows = conn.execute(select(tables.status_events).where(tables.status_events.c.job_id == job_id)
                                .order_by(tables.status_events.c.id)).all()
        return [StatusEvent(id=r.id, job_id=r.job_id, from_status=r.from_status, to_status=r.to_status, source=r.source,
                            note=r.note, at=parse_ts(r.at)) for r in rows]

    # ---------------------------------------------------------------- ports.JobsRepo
    def create_or_merge(self, job: JobUpsert) -> IngestResult:
        with write_transaction(self._engine) as conn:
            if job.merge_into is None:
                return self._create(conn, job)
            return self._merge(conn, job)

    def set_score(self, job_id: str, score_5: float, fit_summary: str | None, gaps: str | None) -> None:
        if not 0 <= score_5 <= 5:
            raise ValueError("score_5 must be between 0 and 5")
        with write_transaction(self._engine) as conn:
            self._require(conn, job_id)
            conn.execute(update(J).where(J.c.job_id == job_id).values(score_5=score_5, fit_summary=fit_summary, gaps=gaps))

    def set_status(self, job_id: str, to_status: JobStatus, source: StatusSource, note: str | None = None) -> bool:
        with write_transaction(self._engine) as conn:
            return self._set_status(conn, job_id, to_status, source, note)

    def mark_prepared(self, job_id: str, cv_flag: str | None, folder: str, prepared_at: datetime) -> None:
        try:
            clean_relative(folder)
        except SandboxError as exc:
            raise ValueError("folder must be a plain relative path") from exc
        if cv_flag is not None and len(cv_flag) > MAX_CV_FLAG:
            raise ValueError("cv_flag is too long")
        with write_transaction(self._engine) as conn:
            self._require(conn, job_id)
            conn.execute(update(J).where(J.c.job_id == job_id).values(
                cv_flag=cv_flag, folder=folder, prepared_at=to_text(prepared_at)))

    def mark_reviewed(self, job_id: str, reviewed_at: datetime) -> None:
        with write_transaction(self._engine) as conn:
            self._require(conn, job_id)
            conn.execute(update(J).where(J.c.job_id == job_id).values(reviewed_at=to_text(reviewed_at)))

    # ---------------------------------------------------------------- user edits (PATCH /api/jobs/{id})
    def patch(self, job_id: str, patch: JobPatch) -> Job:
        provided = patch.model_fields_set
        now = self._now()
        with write_transaction(self._engine) as conn:
            row = self._require(conn, job_id)
            values: dict[str, Any] = {"updated_by": "user"}
            if "notes" in provided:
                values["notes"] = patch.notes
            if "applied_at" in provided:
                values["applied_at"] = to_text(patch.applied_at) if patch.applied_at else None
            if "follow_up_due" in provided:
                values["follow_up_due"] = patch.follow_up_due.isoformat() if patch.follow_up_due else None
            if patch.status is not None:
                self._set_status(conn, job_id, patch.status, "user", None)
                if patch.status == "Applied" and "applied_at" not in provided and not row.applied_at:
                    values["applied_at"] = to_text(now)
            conn.execute(update(J).where(J.c.job_id == job_id).values(**values))
            return row_to_job(conn.execute(select(J).where(J.c.job_id == job_id)).one())

    # ---------------------------------------------------------------- internals
    def _require(self, conn: Connection, job_id: str):
        row = conn.execute(select(J).where(J.c.job_id == job_id)).first()
        if row is None:
            raise NotFoundError(job_id)
        return row

    def _set_status(self, conn: Connection, job_id: str, to_status: str, source: str, note: str | None) -> bool:
        row = self._require(conn, job_id)
        if row.status in USER_OWNED and source != "user":
            return False
        if row.status == to_status:
            return True
        conn.execute(update(J).where(J.c.job_id == job_id).values(status=to_status, updated_by=source))
        conn.execute(insert(tables.status_events).values(
            job_id=job_id, from_status=row.status, to_status=to_status, source=source, note=note, at=to_text(self._now())))
        return True

    def _next_id(self, conn: Connection) -> str:
        highest = 0
        for (job_id,) in conn.execute(select(J.c.job_id)):
            match = _JOB_NUMBER.match(job_id)
            if match:
                highest = max(highest, int(match.group(1)))
        return f"J-{highest + 1:04d}"

    def _create(self, conn: Connection, job: JobUpsert) -> IngestResult:
        known = conn.execute(select(tables.job_url_keys.c.job_id).where(
            tables.job_url_keys.c.url_key.in_(job.url_keys))).first()
        if known:
            return IngestResult(status="duplicate", job_id=known.job_id, reasons=["url key already known"])
        now = to_text(self._now())
        job_id = self._next_id(conn)
        conn.execute(insert(J).values(
            job_id=job_id, posting_id=job.posting_id, first_seen=now, company=job.company, company_key=job.company_key,
            role=job.role, role_key=job.role_key, location=job.location, city_key=job.city_key,
            work_mode=job.work_mode, url=job.url, apply_url=job.apply_url, listing_key=job.listing_key,
            possible_duplicate_of=job.possible_duplicate_of, is_agency=int(job.is_agency), origin=job.origin,
            status="Needs scoring", updated_by="system", created_at=now))
        conn.execute(insert(tables.status_events).values(
            job_id=job_id, from_status=None, to_status="Needs scoring", source="system", note=None, at=now))
        self._record_sighting(conn, job_id, job, now)
        return IngestResult(status="new", job_id=job_id, reasons=[])

    def _merge(self, conn: Connection, job: JobUpsert) -> IngestResult:
        row = conn.execute(select(J).where(J.c.job_id == job.merge_into)).first()
        if row is None:
            return IngestResult(status="rejected", job_id=None, reasons=["unknown job"])
        now = to_text(self._now())
        changed = self._record_sighting(conn, row.job_id, job, now)
        if row.status in USER_OWNED:  # contract: url keys and a source row only, nothing the user can see changes
            return IngestResult(status="merged" if changed else "duplicate", job_id=row.job_id, reasons=[])
        allowed = _mergeable_fields(job, row.url)
        fills = {f: getattr(job, f) for f in _FILLABLE if f in allowed and getattr(job, f) and not getattr(row, f)}
        if job.possible_duplicate_of and not row.possible_duplicate_of:
            fills["possible_duplicate_of"] = job.possible_duplicate_of
        if fills:
            conn.execute(update(J).where(J.c.job_id == row.job_id).values(**fills))
        return IngestResult(status="merged" if (changed or fills) else "duplicate", job_id=row.job_id, reasons=[])

    def _record_sighting(self, conn: Connection, job_id: str, job: JobUpsert, now: str) -> bool:
        changed = False
        for key in job.url_keys:
            owner = conn.execute(select(tables.job_url_keys.c.job_id).where(tables.job_url_keys.c.url_key == key)).first()
            if owner is None:
                conn.execute(insert(tables.job_url_keys).values(url_key=key, job_id=job_id, seen_at=now))
                changed = True
        src = tables.job_sources
        same_source = and_(src.c.job_id == job_id, src.c.url == job.source.url,
                           src.c.source_id.is_(None) if job.source.source_id is None else src.c.source_id == job.source.source_id)
        if conn.execute(select(src.c.job_id).where(same_source)).first() is None:
            conn.execute(insert(src).values(job_id=job_id, source_id=job.source.source_id, label=job.source.label,
                                            url=job.source.url, seen_at=now))
            changed = True
        return changed
