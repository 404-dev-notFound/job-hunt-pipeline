"""Pieces of the composition root that the api and the worker both need (WP11).

Import-pure on purpose: no network client, no SDK, no subprocess, so `jhp.api` may import it (the egress
check follows the api's import closure). The worker-only half (LLM router, scanner client, handler
configuration) is jhp/wiring.py; the api-only half is jhp/api/wiring.py.
"""
from __future__ import annotations

from sqlalchemy import Engine, func, select

from contracts import tables
from contracts.api_models import ScheduleUpdate
from contracts.models import Job
from contracts.ports import Clock, JobsRepo, SecretStore, SettingsRepo
from jhp.core.config import AppConfig
from jhp.cv.deps import CvApiServices
from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore
from jhp.cv.ports import ContactContext, JobContext
from jhp.cv.tasks import TaskQueue as CvTaskQueue
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.db.logs import TaskQueue
from jhp.onboarding.ports import SeedEntry
from jhp.onboarding.store import SqlProfileRepo
from jhp.onboarding.wizard import WizardService
from jhp.pipeline.store import RunStore


class SqlScheduleWriter:
    """The wizard's last step is the same write as PUT /api/schedule (WP6 owns the table)."""

    def __init__(self, store: RunStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    def apply(self, update: ScheduleUpdate) -> None:
        self._store.save_schedule(update, self._clock.now())


class SqlFactsReader:
    """How many fact cards the user has confirmed: the only thing the schedule gate reads from `fact_base`."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def confirmed_count(self) -> int:
        facts = tables.fact_base
        with self._engine.connect() as conn:
            return int(conn.execute(select(func.count()).select_from(facts).where(facts.c.status == "confirmed")).scalar() or 0)


class NoSeed:
    """Placeholder until the scanner package's seed loader is wired: the wizard shows an empty seed list."""

    def load(self) -> list[SeedEntry]:
        return []


def build_wizard_service(engine: Engine, settings: SettingsRepo, secrets: SecretStore, clock: Clock,
                         seed=None, facts=None) -> WizardService:
    return WizardService(
        settings=settings, profiles=SqlProfileRepo(engine), secrets=secrets, tasks=TaskQueue(engine, clock.now),
        schedule=SqlScheduleWriter(RunStore(engine), clock), facts=facts or SqlFactsReader(engine),
        seed=seed or NoSeed(), clock=clock)


class SqlJobContexts:
    """Read-only view over jobs + postings for tailoring and drafts. The posting text is untrusted DATA."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, job_id: str) -> JobContext | None:
        jobs, postings = tables.jobs, tables.postings
        query = (select(jobs.c.company, jobs.c.role, jobs.c.location, postings.c.description_text)
                 .select_from(jobs.outerjoin(postings, postings.c.id == jobs.c.posting_id)).where(jobs.c.job_id == job_id))
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
        if row is None:
            return None
        return JobContext(job_id=job_id, company=row.company or "", role=row.role or "", location=row.location,
                          posting_text=row.description_text or "")


class SqlContactLookup:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, contact_id: int) -> ContactContext | None:
        contacts = tables.contacts
        with self._engine.connect() as conn:
            row = conn.execute(select(contacts.c.id, contacts.c.job_id, contacts.c.name, contacts.c.title)
                               .where(contacts.c.id == contact_id)).first()
        return None if row is None else ContactContext(contact_id=row.id, job_id=row.job_id, name=row.name, title=row.title)


class JobsAsReader:
    """The CV routes ask for `get_job`; the jobs repository calls it `get`."""

    def __init__(self, jobs: JobsRepo | SqlJobsRepo) -> None:
        self._jobs = jobs

    def get_job(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)


def build_cv_api_services(engine: Engine, config: AppConfig, clock: Clock) -> CvApiServices:
    profiles = SqlProfileRepo(engine)
    jobs = SqlJobsRepo(engine)
    return CvApiServices(
        facts=FactStore(engine), docs=DocumentStore(engine, clock.now), blobs=BlobStore(config.data_dir, config.workspace_dir),
        profile=profiles, jobs=jobs, job_reader=JobsAsReader(jobs), tasks=CvTaskQueue(engine, clock.now), now=clock.now)
