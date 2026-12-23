"""A faithful stand-in for WP1's JobsRepo, writing the real jobs tables so the SQL job index sees its rows."""
from __future__ import annotations

from datetime import datetime, timezone

from contracts import tables
from contracts.models import USER_OWNED, IngestResult
from contracts.ports import JobUpsert
from sqlalchemy import Engine, func, select, update


class FakeJobsRepo:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.calls: list[JobUpsert] = []
        self.status_calls: list[tuple[str, str, str]] = []
        self.scores: dict[str, tuple[float, str | None, str | None]] = {}
        self.fail_next = False

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def create_or_merge(self, job: JobUpsert) -> IngestResult:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("boom with private text")
        self.calls.append(job)
        j, keys, sources = tables.jobs, tables.job_url_keys, tables.job_sources
        with self.engine.begin() as conn:
            if job.merge_into is None:
                n = (conn.execute(select(func.count()).select_from(j)).scalar_one() or 0) + 1
                job_id = f"J-{n:04d}"
                conn.execute(j.insert().values(
                    job_id=job_id, posting_id=job.posting_id, first_seen=self._now(), company=job.company,
                    company_key=job.company_key, role=job.role, role_key=job.role_key, location=job.location,
                    city_key=job.city_key, work_mode=job.work_mode, url=job.url, apply_url=job.apply_url,
                    listing_key=job.listing_key, possible_duplicate_of=job.possible_duplicate_of,
                    is_agency=int(job.is_agency), origin=job.origin, status="Needs scoring", created_at=self._now()))
                status = "new"
            else:
                job_id = job.merge_into
                current = conn.execute(select(j.c.status).where(j.c.job_id == job_id)).scalar_one()
                status = "merged"
                if current not in USER_OWNED and job.apply_url:
                    conn.execute(update(j).where(j.c.job_id == job_id, j.c.apply_url.is_(None)).values(apply_url=job.apply_url))
            for key in job.url_keys:
                if conn.execute(select(keys.c.url_key).where(keys.c.url_key == key)).first() is None:
                    conn.execute(keys.insert().values(url_key=key, job_id=job_id, seen_at=self._now()))
            conn.execute(sources.insert().values(job_id=job_id, source_id=job.source.source_id, label=job.source.label,
                                                 url=job.source.url, seen_at=self._now()))
        return IngestResult(status=status, job_id=job_id, reasons=[])

    def set_score(self, job_id: str, score_5: float, fit_summary: str | None, gaps: str | None) -> None:
        self.scores[job_id] = (score_5, fit_summary, gaps)
        with self.engine.begin() as conn:
            conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id)
                         .values(score_5=score_5, fit_summary=fit_summary, gaps=gaps))

    def set_status(self, job_id: str, to_status: str, source: str, note: str | None = None) -> bool:
        with self.engine.begin() as conn:
            current = conn.execute(select(tables.jobs.c.status).where(tables.jobs.c.job_id == job_id)).scalar_one()
            if current in USER_OWNED and source != "user":
                return False
            conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id).values(status=to_status))
        self.status_calls.append((job_id, to_status, source))
        return True

    def mark_prepared(self, job_id, cv_flag, folder, prepared_at) -> None:
        raise NotImplementedError

    def mark_reviewed(self, job_id, reviewed_at) -> None:
        raise NotImplementedError
