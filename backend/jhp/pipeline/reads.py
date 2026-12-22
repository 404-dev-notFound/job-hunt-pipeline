"""Read-only SQL adapter for PipelineReads. SELECTs only: every write goes through a repository port."""
from __future__ import annotations

import json

from pydantic import ValidationError
from sqlalchemy import Engine, select

from contracts import tables
from contracts.models import ScanSource
from jhp.pipeline.clock import from_iso
from jhp.pipeline.ports import ContactView, DocView, JobView

MAX_SOURCES = 1000


class SqlPipelineReads:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def jobs_needing_scoring(self, limit: int) -> list[str]:
        j = tables.jobs
        with self.engine.connect() as conn:
            rows = conn.execute(select(j.c.job_id).where(j.c.status == "Needs scoring")
                                .order_by(j.c.created_at, j.c.job_id).limit(max(0, limit))).all()
        return [r.job_id for r in rows]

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
