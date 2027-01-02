"""The worker's composition root (WP11): every real implementation is bound here and nowhere else.

`jhp.worker.main.load_services` imports this module and calls `build_services(engine)`. Binding happens once per
process, in this order: key and secret store, repositories, the LLM router (budget guard, breaker, cache, ledger),
the module-level handler configuration (test_ai_key, propose_template), then the pipeline `Services`.

A pipeline port whose package is not merged yet stays unbound and `build_services` returns None: the worker then
keeps serving the schedule and the task queue, and queued runs wait (a warning names what is missing). Nothing
here is a test double; the doubles of the end-to-end test live in tests/ only.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, func, select

from contracts import tables
from contracts.env import ENV_VARS
from contracts.ports import Clock, SettingsRepo
from jhp.composition import SqlContactLookup, SqlJobContexts, build_wizard_service
from jhp.core import crypto
from jhp.core.config import AppConfig, load_config
from jhp.cv.builder import CvPipeline
from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore
from jhp.cv.parse import CvParser
from jhp.cv.render_client import SpoolRenderClient
from jhp.db.contacts_repo import SqlContactsRepo
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.db.key_rotation import resolve_master_key
from jhp.db.secret_store import DbSecretStore
from jhp.db.settings_repo import SqlSettingsRepo
from jhp.db.integration_secrets import register_integration_secrets
from jhp.drafts.service import DraftService
from jhp.integrations.apollo import ApolloLimits
from jhp.integrations.wiring import IntegrationServices
from jhp.llm.breaker import BLOCKING_STATUSES, CircuitBreaker
from jhp.llm.budget import BudgetGuard
from jhp.llm.factory import default_factory
from jhp.llm.governor import DailyCalls, Governor, limits_from_env
from jhp.llm.ledger import CacheStore, SqlEgressLog, UsageLedger
from jhp.db.followups import FollowUps
from jhp.integrations.gmail_followups import GmailFollowUps
from jhp.worker.followups import FollowUpWorker
from jhp.llm.prompts import SPECS, PromptLibrary
from jhp.llm.router import Router
from jhp.onboarding import deps as onboarding_deps
from jhp.onboarding.store import SqlProfileRepo
from jhp.pipeline.clock import SystemClock
from jhp.pipeline.events import DbEventSink
from jhp.pipeline.ports import BudgetCheck, RunUsage
from jhp.pipeline.reads import SqlPipelineReads
from jhp.pipeline.refilter import StoredPostingRefilter
from jhp.pipeline.services import Services
from jhp.domain.ingest import SqlIngestService
from jhp.scoring.service import PromptSpec, SqlScorer
from jhp.scoring.weights import RUBRIC_VERSION
from jhp.sources.describe import PostingDescriber
from jhp.sources.results import ScanResultsStore
from jhp.sources.scan_step import SourceScanStage
from jhp.sources.scanner_client import HttpScannerClient
from jhp.sources.seeds import apply_wizard_choices, import_default_seed
from jhp.sources.sinks import InboxSink, NetworkLogSink
from jhp.sources.store import SourcesStore
from jhp.worker.handlers import ai as ai_handlers
from jhp.worker.handlers import cv as cv_handlers
from jhp.worker.handlers.integrations import AlertsSourceImpl, HandlerContext, default_fetcher_factory

log = logging.getLogger("jhp.wiring")


class LibraryPrompts:
    """WP3's `PromptSource` over WP4's prompt library: versioned templates (evaluate-v5: five dimensions, at least one
    verbatim quote each) instead of the scorer's static stand-in. The profile brief stays the scorer's own prefix block,
    so the library renders no profile context here; the posting travels only in `untrusted_text` (the provider wraps it)."""

    def __init__(self, library: PromptLibrary) -> None:
        self._library = library

    def _spec(self, name: str, **context: str) -> PromptSpec:
        rendered = self._library.render(name, **context)
        system = "\n\n".join((rendered.system, *rendered.prefix_blocks))
        return PromptSpec(name, rendered.version, system, SPECS[name].max_output_tokens, SPECS[name].timeout_s)

    def triage(self) -> PromptSpec:
        return self._spec("triage")

    def evaluate(self) -> PromptSpec:
        return self._spec("evaluate", rubric_version=RUBRIC_VERSION)


class LazyScannerClient:
    """The scanner client, built on first use: the token file is read when a scan or fetch is actually made, so the worker
    starts (and serves every other task) even if the scanner token is not there yet. The token is never logged."""

    def __init__(self) -> None:
        self._client: HttpScannerClient | None = None

    def _get(self) -> HttpScannerClient:
        if self._client is None:
            self._client = HttpScannerClient.from_env()
        return self._client

    def scan(self, req):
        return self._get().scan(req)

    def fetch_posting(self, url: str):
        return self._get().fetch_posting(url)

    def liveness(self, items):
        return self._get().liveness(items)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()


class LlmBudget:
    """The pipeline's BudgetPort over WP4's ledger: ask before an AI step, read the run's spend when closing."""

    def __init__(self, engine: Engine, ledger: UsageLedger, settings: SettingsRepo) -> None:
        self._engine = engine
        self._ledger = ledger
        self._settings = settings

    def triage_batch_size(self) -> int | None:
        ai = self._settings.get().ai
        return 3 if ai.provider == "openai_compatible" else None

    def usage(self, run_id: int) -> RunUsage:
        spend, steps = tables.ai_usage, tables.run_steps
        query = (select(func.coalesce(func.sum(spend.c.tokens_in), 0), func.coalesce(func.sum(spend.c.tokens_out), 0),
                        func.coalesce(func.sum(spend.c.est_cost_usd), 0.0))
                 .select_from(spend.join(steps, steps.c.id == spend.c.run_step_id)).where(steps.c.run_id == run_id))
        with self._engine.connect() as conn:
            tokens_in, tokens_out, usd = conn.execute(query).one()
        return RunUsage(tokens_in=int(tokens_in), tokens_out=int(tokens_out), est_cost_usd=float(usd))

    def check(self, run_id: int) -> BudgetCheck:
        ai = self._settings.get().ai
        if ai.status in BLOCKING_STATUSES:
            return BudgetCheck(False, "ai_paused")
        caps, run = ai.caps, self.usage(run_id)
        day_usd, day_tokens = self._ledger.today()
        month_usd, _ = self._ledger.month()
        for reason, spent, cap in (
            ("run_usd", run.est_cost_usd, caps.usd_per_run), ("run_tokens", run.tokens_in + run.tokens_out, caps.tokens_per_run),
            ("day_usd", day_usd, caps.usd_per_day), ("day_tokens", day_tokens, caps.tokens_per_day),
            ("month_usd", month_usd, caps.usd_per_month),
        ):
            if spent >= cap:
                return BudgetCheck(False, reason)
        return BudgetCheck(True)


@dataclass
class WorkerWiring:
    config: AppConfig
    engine: Engine
    clock: Clock
    secrets: DbSecretStore
    settings: SqlSettingsRepo
    router: Router
    library: PromptLibrary
    budget: LlmBudget
    daily: DailyCalls
    cv: CvPipeline
    drafts: DraftService
    documents: DocumentStore
    parser: CvParser
    integrations: HandlerContext
    scanner: LazyScannerClient
    sources: SourcesStore


@dataclass
class _CvStack:
    cv: CvPipeline
    drafts: DraftService
    parser: CvParser
    docs: DocumentStore


def _cv_stack(engine: Engine, config: AppConfig, clock: Clock, router: Router, settings: SqlSettingsRepo) -> _CvStack:
    """WP5: the CV builder, the drafts service and the parse_cv parser share one fact store, one document store and the
    spool render client (the render sidecar has no network; the worker talks to it through the spool volume)."""
    facts, docs = FactStore(engine), DocumentStore(engine, clock.now)
    blobs = BlobStore(config.data_dir, config.workspace_dir)
    render = SpoolRenderClient(os.environ.get("JHP_SPOOL_DIR", ENV_VARS["JHP_SPOOL_DIR"].default))
    contexts, profiles, jobs = SqlJobContexts(engine), SqlProfileRepo(engine), SqlJobsRepo(engine)
    cv = CvPipeline(llm=router, render=render, facts=facts, docs=docs, blobs=blobs, jobs=jobs, contexts=contexts,
                    profile=profiles, now=clock.now)
    drafts = DraftService(llm=router, facts=facts, docs=docs, blobs=blobs, contexts=contexts, profile=profiles,
                          contacts=SqlContactsRepo(engine), contact_lookup=SqlContactLookup(engine), now=clock.now)
    return _CvStack(cv, drafts, CvParser(llm=router, render=render, facts=facts, docs=docs, blobs=blobs), docs)


def _integrations(engine: Engine, config: AppConfig, secrets: DbSecretStore, settings: SqlSettingsRepo,
                  clock: Clock, scanner: LazyScannerClient) -> HandlerContext:
    """WP9: the context its task handlers read as `ctx.services.integrations`. Outbound calls go through its SafeFetcher
    (https/443, public addresses only, host-only network_log rows) or the scanner client (fetch_url)."""
    register_integration_secrets(engine)
    services = IntegrationServices.create(engine, secrets, settings, clock=clock, extension_id=config.extension_id,
                                          public_origin=config.public_origin, contacts=SqlContactsRepo(engine))
    return HandlerContext(services=services, fetcher_for=default_fetcher_factory(services), scanner=scanner,
                          apollo_limits=ApolloLimits.load_default())


def wire_worker(engine: Engine, config: AppConfig | None = None, master_key: bytes | None = None) -> WorkerWiring:
    """Open the stores, build the LLM router and bind the module-level handler dependencies."""
    config = config or load_config()
    key = master_key or resolve_master_key(engine, config.master_key_file, crypto.load_master_key(config.master_key_file))
    clock = SystemClock()
    secrets, settings = DbSecretStore(engine, key), SqlSettingsRepo(engine)
    ledger = UsageLedger(engine, clock)
    governor = Governor(ledger, limits_from_env(os.environ), clock.now)
    daily = DailyCalls(governor, settings)
    factory = default_factory(secrets, SqlEgressLog(engine, clock), governor)
    router = Router(settings=settings, factory=factory, ledger=ledger,
                    cache=CacheStore(engine, clock), guard=BudgetGuard(ledger), breaker=CircuitBreaker(settings, clock, secrets),
                    clock=clock)
    library = PromptLibrary()
    ai_handlers.configure(ai_handlers.AiHandlerDeps(
        factory=factory, secrets=secrets, settings=settings, clock=clock, library=library, spender=router.spender, daily=daily))
    onboarding_deps.configure(lambda: build_wizard_service(engine, settings, secrets, clock))
    onboarding_deps.configure_llm(lambda: router)
    stack = _cv_stack(engine, config, clock, router, settings)
    scanner = LazyScannerClient()
    import_default_seed(engine)
    cv_handlers.configure(lambda _ctx: stack.parser)
    return WorkerWiring(config=config, engine=engine, clock=clock, secrets=secrets, settings=settings, router=router,
                        library=library, budget=LlmBudget(engine, ledger, settings), daily=daily, cv=stack.cv, drafts=stack.drafts,
                        documents=stack.docs, parser=stack.parser, integrations=_integrations(engine, config, secrets, settings, clock, scanner),
                        scanner=scanner, sources=SourcesStore(engine, clock.now))


def assemble_services(wired: WorkerWiring, *, scorer=None, ingest=None, **optional) -> Services | None:
    """The pipeline's ports over the real repositories. None (and a warning) while a required port is unbound."""
    required = {"scorer": scorer, "ingest": ingest}
    missing = sorted(name for name, port in required.items() if port is None)
    if missing:
        log.warning("pipeline services are not fully wired (missing: %s); queued runs wait", ", ".join(missing))
        return None
    engine, clock = wired.engine, wired.clock
    followups = FollowUpWorker(FollowUps(engine, clock.now), SqlContactsRepo(engine), wired.drafts,
                              GmailFollowUps(wired.integrations.services, wired.integrations.fetcher_for("gmail")),
                              wired.settings, wired.router.reset_run)
    return Services(
        engine=engine, clock=clock, reads=SqlPipelineReads(engine), jobs=SqlJobsRepo(engine), scorer=scorer, ingest=ingest,
        cv=wired.cv, drafts=wired.drafts, documents=wired.documents, settings=wired.settings, profile=SqlProfileRepo(engine),
        workspace=Path(wired.config.workspace_dir), events=DbEventSink(engine, clock.now), budget=wired.budget, daily_calls=wired.daily,
        alerts=AlertsSourceImpl(wired.integrations), integrations=wired.integrations, cv_parser=wired.parser, followups=followups,
        scan=SourceScanStage(wired.scanner, wired.sources, InboxSink(engine, clock), NetworkLogSink(engine),
                             prepare=lambda: apply_wizard_choices(engine, wired.settings),
                             results=ScanResultsStore(engine, clock.now)), **optional)


@dataclass(frozen=True)
class TaskServices:
    """What task handlers read from `ctx.services` while the pipeline Services are not complete: the WP9 context and the
    WP5 parser. They work (paste-URL fetch, Gmail connect, CV parse) whether or not a run can start."""

    integrations: HandlerContext
    cv_parser: CvParser
    scanner: LazyScannerClient


def build_runtime(engine: Engine) -> tuple[Services | None, TaskServices]:
    """Bind everything that exists. Returns the pipeline Services (None while a port is unbound) and the task services."""
    wired = wire_worker(engine)
    jobs, profile = SqlJobsRepo(engine), SqlProfileRepo(engine).get
    ingest = SqlIngestService(engine, jobs, profile, wired.clock)
    scorer = SqlScorer(engine, wired.router, jobs, profile, wired.clock, prompts=LibraryPrompts(wired.library))
    describer = PostingDescriber(engine, wired.scanner, ingest, NetworkLogSink(engine))
    services = assemble_services(wired, scorer=scorer, ingest=ingest, describer=describer,
                                 refilter=StoredPostingRefilter(engine, ingest, profile, wired.clock))
    return services, TaskServices(integrations=wired.integrations, cv_parser=wired.parser, scanner=wired.scanner)


def build_services(engine: Engine) -> Services | None:
    """Pipeline Services only (the contract of jhp.worker.main.load_services)."""
    return build_runtime(engine)[0]
