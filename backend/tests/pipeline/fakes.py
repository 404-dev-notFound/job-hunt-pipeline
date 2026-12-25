"""SQL-backed in-memory-style fakes for every port the pipeline uses (real tables, no network)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import insert, select, update

from contracts import tables
from contracts.api_models import DocumentCreate
from contracts.models import USER_OWNED, IngestResult, NormalizedPosting, Profile, ScoreRecord, Settings
from contracts.ports import ApolloCaps, BuildResult, LLMError
from contracts.models import GuardReport, inbox_payload_json, parse_inbox_payload
from jhp.pipeline.clock import to_iso
from jhp.pipeline.ports import BudgetCheck, RunUsage, ScanSummary


class SimulatedCrash(BaseException):
    """Stands in for a killed process: not an Exception, so no step handler can swallow it."""


class FakeJobsRepo:
    def __init__(self, engine, clock):
        self.engine, self.clock = engine, clock
        self.status_calls: list[tuple[str, str, str]] = []

    def add_job(self, job_id, status="Needs scoring", **extra):
        values = dict(job_id=job_id, status=status, created_at=to_iso(self.clock.now()), company="Acme Example",
                      role=f"Role {job_id}", url=f"https://jobs.example.com/{job_id}")
        values.update(extra)
        with self.engine.begin() as conn:
            conn.execute(insert(tables.jobs).values(**values))

    def create_or_merge(self, job):
        raise NotImplementedError

    def set_score(self, job_id, score_5, fit_summary, gaps):
        with self.engine.begin() as conn:
            conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id).values(
                score_5=score_5, fit_summary=fit_summary, gaps=gaps))

    def set_status(self, job_id, to_status, source, note=None):
        self.status_calls.append((job_id, to_status, source))
        with self.engine.begin() as conn:
            current = conn.execute(select(tables.jobs.c.status).where(tables.jobs.c.job_id == job_id)).scalar()
            if current in USER_OWNED and source != "user":
                return False
            conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id).values(status=to_status))
            conn.execute(insert(tables.status_events).values(job_id=job_id, from_status=current, to_status=to_status,
                                                             source=source, note=note, at=to_iso(self.clock.now())))
        return True

    def mark_prepared(self, job_id, cv_flag, folder, prepared_at: datetime):
        with self.engine.begin() as conn:
            conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id).values(
                cv_flag=cv_flag, folder=folder, prepared_at=to_iso(prepared_at)))

    def mark_reviewed(self, job_id, reviewed_at):
        raise NotImplementedError


class FakeSettingsRepo:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()

    def get(self):
        return self.settings

    def update_section(self, section, patch):
        raise NotImplementedError


class FakeProfileRepo:
    def __init__(self, **kw):
        self.profile = Profile(**kw)

    def get(self):
        return self.profile

    def set_base_cv_document(self, document_id):
        raise NotImplementedError


class FakeDocumentsRepo:
    def __init__(self, engine, clock):
        self.engine, self.clock = engine, clock
        self.added: list[DocumentCreate] = []

    def add(self, doc: DocumentCreate) -> int:
        self.added.append(doc)
        with self.engine.begin() as conn:
            result = conn.execute(insert(tables.documents).values(
                job_id=doc.job_id, kind=doc.kind, path=doc.path, sha256=doc.sha256, size=doc.size, mime=doc.mime,
                created_at=to_iso(self.clock.now())))
            return int(result.inserted_primary_key[0])


class FakeScorer:
    """triage/evaluate set a score (from `scores`, default 4.5) and Queued/Below threshold like WP3's scorer."""

    def __init__(self, jobs: FakeJobsRepo, engine):
        self.jobs, self.engine = jobs, engine
        self.scores: dict[str, float] = {}
        self.triaged: list[str] = []
        self.evaluated: list[str] = []
        self.crash_on: tuple[str, str] | None = None
        self.llm_error: LLMError | None = None

    def _record(self, score: float) -> ScoreRecord:
        return ScoreRecord(fit_100=int(score * 20), score_5=score, band="apply", verdict="ok", confidence="high",
                           penalties=0, weights_used={})

    async def triage(self, job_id):
        if self.crash_on == ("triage", job_id):
            raise SimulatedCrash()
        if self.llm_error:
            raise self.llm_error
        self.triaged.append(job_id)
        score = self.scores.get(job_id, 4.5)
        self.jobs.set_score(job_id, score, "fits", "none")
        self.jobs.set_status(job_id, "Queued" if score >= 4.0 else "Below threshold", "system")
        return self._record(score)

    async def evaluate(self, job_id):
        self.evaluated.append(job_id)
        return self._record(self.scores.get(job_id, 4.5))

    def select_top(self, limit):
        with self.engine.connect() as conn:
            rows = conn.execute(select(tables.jobs.c.job_id).where(tables.jobs.c.status == "Queued")
                                .order_by(tables.jobs.c.score_5.desc(), tables.jobs.c.job_id).limit(limit)).all()
        return [r.job_id for r in rows]


class FakeIngest:
    """process_inbox turns inbox rows into jobs 'Needs scoring' (what WP3's IngestService does)."""

    def __init__(self, engine, jobs: FakeJobsRepo):
        self.engine, self.jobs = engine, jobs
        self.direct: list[NormalizedPosting] = []

    def _next_id(self):
        with self.engine.connect() as conn:
            count = conn.execute(select(tables.jobs.c.job_id)).all()
        return f"J-{len(count) + 1:04d}"

    def ingest(self, p):
        self.direct.append(p)
        self.jobs.add_job(self._next_id(), company=p.company, role=p.title, url=p.url)
        return IngestResult(status="new", job_id=None)

    def process_inbox(self, limit):
        results = []
        with self.engine.connect() as conn:
            rows = conn.execute(select(tables.inbox).where(tables.inbox.c.processed_at.is_(None))
                                .order_by(tables.inbox.c.id).limit(limit)).all()
        for row in rows:
            posting = parse_inbox_payload(row.payload)
            job_id = self._next_id()
            self.jobs.add_job(job_id, company=posting.company, role=posting.title, url=posting.url,
                              apply_url=posting.apply_url, origin="match")
            with self.engine.begin() as conn:
                conn.execute(update(tables.inbox).where(tables.inbox.c.id == row.id).values(
                    processed_at="2026-12-09T06:00:00Z", result=json.dumps({"status": "new", "job_id": job_id})))
            results.append(IngestResult(status="new", job_id=job_id))
        return results


class InboxSink:
    """PostingSink that lands scanner postings in `inbox` (WP2's insert path)."""

    def __init__(self, engine, clock):
        self.engine, self.clock = engine, clock
        self.count = 0

    def add(self, posting):
        self.count += 1
        with self.engine.begin() as conn:
            conn.execute(insert(tables.inbox).values(
                client_id=f"fake-{self.count}-{posting.url}", origin=posting.origin, source_id=posting.source_id,
                payload=inbox_payload_json(posting), received_at=to_iso(self.clock.now())))
        return True


class FakeCv:
    def __init__(self, workspace: Path, documents: FakeDocumentsRepo):
        self.workspace, self.documents = workspace, documents
        self.built: list[str] = []
        self.crash_on: str | None = None
        self.base_used = False
        self.engine = documents.engine

    async def build(self, job_id):
        if self.crash_on == job_id:
            raise SimulatedCrash()
        self.built.append(job_id)
        return BuildResult(job_id=job_id, base_used=self.base_used, tex_document_id=None, pdf_document_id=None,
                           guard_report=GuardReport(ok=True))


class FakeDrafts:
    def __init__(self, workspace: Path, engine):
        self.workspace, self.engine = workspace, engine
        self.answered: list[str] = []
        self.covers: list[str] = []
        self.cover_error: Exception | None = None
        self.outreach_calls: list[tuple[str, int]] = []

    async def answers(self, job_id):
        self.answered.append(job_id)
        with self.engine.connect() as conn:
            row = conn.execute(select(tables.jobs.c.company, tables.jobs.c.role).where(tables.jobs.c.job_id == job_id)).first()
        from jhp.pipeline.folders import application_folder
        folder = self.workspace / application_folder(job_id, row.company, row.role) if row else self.workspace
        path = folder / "answers.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("## Why this company\nBecause it fits.\n", encoding="utf-8")
        return path

    async def cover(self, job_id):
        self.covers.append(job_id)
        if self.cover_error is not None:
            raise self.cover_error
        return self.workspace / "cover.md"

    async def outreach(self, job_id, contact_id):
        self.outreach_calls.append((job_id, contact_id))
        with self.engine.begin() as conn:
            conn.execute(update(tables.contacts).where(tables.contacts.c.id == contact_id).values(
                email_subject="Hello", email_body="Draft body"))
        return self.workspace / "outreach.md"


class FakeApollo:
    def __init__(self, engine, clock):
        self.engine, self.clock = engine, clock
        self.calls: list[tuple[str, ApolloCaps]] = []

    def contacts_for(self, job_id, caps):
        self.calls.append((job_id, caps))
        with self.engine.begin() as conn:
            result = conn.execute(insert(tables.contacts).values(
                job_id=job_id, name="Pat Example", email="pat@example.com", source="apollo", credit_used=1,
                created_at=to_iso(self.clock.now())))
            return [int(result.inserted_primary_key[0])]


class FakeBudget:
    def __init__(self):
        self.ok = True
        self.checks = 0
        self.totals = RunUsage(1000, 200, 0.05)

    def check(self, run_id):
        self.checks += 1
        return BudgetCheck(self.ok, None if self.ok else "cap")

    def usage(self, run_id):
        return self.totals


class FakeScanStage:
    def __init__(self, summary: ScanSummary | None = None, error: Exception | None = None):
        self.summary, self.error, self.calls = summary or ScanSummary(sources_ok=1, postings=0), error, 0

    def run(self, run_id):
        self.calls += 1
        if self.error:
            raise self.error
        return self.summary
