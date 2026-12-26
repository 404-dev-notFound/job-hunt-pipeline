"""The worker's composition root binds real implementations (no doubles) and fails closed when a port is missing."""
import logging

import pytest

from sqlalchemy import insert

from contracts import tables
from contracts.models import TaskKind
from jhp.llm.ledger import UsageLedger
from jhp.onboarding import deps as onboarding_deps
from jhp.onboarding.wizard import WizardService
from jhp.pipeline.ports import BudgetPort
from jhp.pipeline.services import Services
from jhp.worker.handlers import ai as ai_handlers
from jhp.worker.registry import load_handlers
from jhp.wiring import assemble_services


class Port:
    """Stands in for a package that is not merged yet: only its presence matters to `assemble_services`."""


# Kinds with no handler yet (none). A new TaskKind without a handler fails this test; list it here only on purpose.
NOT_YET_HANDLED: set = set()


def test_every_task_kind_has_exactly_one_handler(worker_env):
    registry = load_handlers()
    assert registry.errors == []  # a module that fails to import, or two modules claiming one kind, is an error
    unhandled = {kind for kind in TaskKind if kind not in registry.handlers}
    assert unhandled == NOT_YET_HANDLED
    assert len(set(registry.owners.values())) >= 6  # owners are distinct modules, each kind one owner


def test_the_ai_handlers_use_the_routers_spender_so_every_call_is_capped_and_ledgered(worker_env):
    _, wired = worker_env
    deps = ai_handlers._deps
    assert deps is not None
    assert deps.spender is wired.router.spender
    assert deps.secrets is wired.secrets and deps.settings is wired.settings and deps.library is wired.library


def test_the_wizard_handler_gets_the_real_wizard_and_the_router(worker_env):
    _, wired = worker_env
    assert isinstance(onboarding_deps.build_service(), WizardService)
    assert onboarding_deps.build_llm() is wired.router


def test_the_worker_reads_the_key_the_api_stored(worker_env):
    services, wired = worker_env
    services.secrets.put("ai:anthropic", "sk-ant-unit-test-value-0000")
    assert wired.secrets.get("ai:anthropic") == "sk-ant-unit-test-value-0000"


def test_a_missing_port_leaves_the_pipeline_unwired_with_a_named_warning(worker_env, caplog):
    _, wired = worker_env
    with caplog.at_level(logging.WARNING, logger="jhp.wiring"):
        assert assemble_services(wired, scorer=Port(), ingest=None) is None
    assert "ingest" in caplog.text and "scorer" not in caplog.text


def test_all_ports_bound_gives_services_over_the_real_repositories(worker_env):
    services, wired = worker_env
    built = assemble_services(wired, scorer=Port(), ingest=Port())
    assert isinstance(built, Services)
    assert built.budget is wired.budget and isinstance(built.budget, BudgetPort)
    assert built.settings is wired.settings and built.engine is wired.engine
    assert type(built.jobs).__name__ == "SqlJobsRepo" and type(built.reads).__name__ == "SqlPipelineReads"
    assert built.cv is wired.cv and built.drafts is wired.drafts and built.documents is wired.documents
    assert type(built.events).__name__ == "DbEventSink" and built.workspace == wired.config.workspace_dir


def test_the_cv_stack_shares_one_router_and_one_render_client_and_parse_cv_is_configured(worker_env):
    from jhp.cv.builder import CvPipeline
    from jhp.cv.parse import CvParser
    from jhp.drafts.service import DraftService
    from jhp.worker.handlers import cv as cv_handlers

    _, wired = worker_env
    assert isinstance(wired.cv, CvPipeline) and isinstance(wired.drafts, DraftService)
    assert wired.cv.llm is wired.router and wired.drafts.llm is wired.router
    assert wired.cv.render is not None and wired.cv.facts is wired.drafts.facts
    parser = cv_handlers._factory(None)
    assert isinstance(parser, CvParser) and parser.llm is wired.router and parser.render is wired.cv.render


def test_job_context_reads_the_posting_text_and_contact_lookup_reads_the_job(worker_env):
    from sqlalchemy import insert

    from jhp.composition import SqlContactLookup, SqlJobContexts

    services, wired = worker_env
    with wired.engine.begin() as conn:
        posting = conn.execute(insert(tables.postings).values(
            url_key="example.com/jobs/1", description_text="Build data pipelines.")).inserted_primary_key[0]
        conn.execute(insert(tables.jobs).values(job_id="J-0001", posting_id=posting, status="Queued", company="Example Corp",
                                                role="Data Engineer", location="Dubai", created_at="2026-12-09T06:00:00Z"))
        conn.execute(insert(tables.jobs).values(job_id="J-0002", status="Queued", created_at="2026-12-09T06:00:00Z"))
        contact = conn.execute(insert(tables.contacts).values(job_id="J-0001", name="Alex Example", title="Recruiter",
                                                              created_at="2026-12-09T06:00:00Z")).inserted_primary_key[0]
    contexts = SqlJobContexts(wired.engine)
    ctx = contexts.get("J-0001")
    assert (ctx.company, ctx.role, ctx.location, ctx.posting_text) == ("Example Corp", "Data Engineer", "Dubai", "Build data pipelines.")
    assert contexts.get("J-0002").posting_text == "" and contexts.get("J-9999") is None
    found = SqlContactLookup(wired.engine).get(contact)
    assert (found.job_id, found.name, found.title) == ("J-0001", "Alex Example", "Recruiter")
    assert SqlContactLookup(wired.engine).get(999) is None


def add_run_step(engine, run_id):
    with engine.begin() as conn:
        conn.execute(insert(tables.runs).values(trigger="manual", status="running", started_at="2026-12-09T06:00:00Z"))
        return conn.execute(insert(tables.run_steps).values(run_id=run_id, name="evaluate", job_id="J-0001")).inserted_primary_key[0]


def record_usage(wired, step_id, usd, tokens_in=100, tokens_out=50):
    UsageLedger(wired.engine, wired.clock).record(run_step_id=step_id, provider="anthropic", model="m", tier="score",
                                                  tokens_in=tokens_in, tokens_out=tokens_out, tokens_cached=0, est_cost_usd=usd)


def test_budget_usage_sums_only_the_runs_own_steps(worker_env):
    _, wired = worker_env
    step = add_run_step(wired.engine, 1)
    record_usage(wired, step, 0.25)
    record_usage(wired, step, 0.5, 10, 5)
    record_usage(wired, None, 9.0)  # a key test outside any run
    usage = wired.budget.usage(1)
    assert (usage.tokens_in, usage.tokens_out, round(usage.est_cost_usd, 6)) == (110, 55, 0.75)
    assert wired.budget.usage(2).est_cost_usd == 0


def test_budget_check_stops_at_each_cap_and_when_the_key_is_bad(worker_env):
    _, wired = worker_env
    assert wired.budget.check(1).ok
    caps = wired.settings.get().ai.caps
    step = add_run_step(wired.engine, 1)
    record_usage(wired, step, caps.usd_per_run)
    verdict = wired.budget.check(1)
    assert not verdict.ok and verdict.reason == "run_usd"
    assert wired.budget.check(2).ok  # another run: the day and month totals are still far below their caps
    wired.settings.update_section("ai", {"status": "invalid_key"})
    assert wired.budget.check(2).reason == "ai_paused"


def test_load_services_returns_none_when_the_module_is_absent(monkeypatch, caplog):
    import importlib

    from jhp.worker import main as worker_main

    def missing(name):
        raise ModuleNotFoundError("No module named 'jhp.wiring'", name="jhp.wiring")

    monkeypatch.setattr(importlib, "import_module", missing)
    with caplog.at_level(logging.WARNING, logger="jhp.worker"):
        assert worker_main.load_services(None) is None
    assert "not available" in caplog.text


def worker_environment(monkeypatch, wired):
    for name, value in (("JHP_DATA_DIR", str(wired.config.data_dir)), ("JHP_SECRETS_DIR", str(wired.config.secrets_dir)),
                        ("JHP_WORKSPACE_DIR", str(wired.config.workspace_dir)), ("JHP_ENV", "test")):
        monkeypatch.setenv(name, value)


def test_build_services_now_binds_every_port_so_the_worker_no_longer_waits(worker_env, monkeypatch):
    from jhp.domain.ingest import SqlIngestService
    from jhp.scoring.service import SqlScorer
    from jhp.worker import main as worker_main
    from jhp.wiring import LibraryPrompts

    services, wired = worker_env
    worker_environment(monkeypatch, wired)
    built = worker_main.load_services(services.engine)
    assert isinstance(built, Services) and isinstance(built.scorer, SqlScorer) and isinstance(built.ingest, SqlIngestService)
    assert isinstance(built.scorer.prompts, LibraryPrompts) and type(built.scorer.router).__name__ == "Router"
    assert built.scan is not None and built.cv is not None and built.drafts is not None and built.alerts is not None
    assert built.refilter is not None and built.refilter.ingest is built.ingest
    assert worker_main.build_service(services.engine, wired.config.data_dir, built).runner is not None


def test_task_handlers_read_the_same_dependencies_as_the_pipeline(worker_env, monkeypatch):
    """paste-URL, Gmail, CV and detect_source tasks read ctx.services: the pipeline Services carry them."""
    from jhp.cv.parse import CvParser
    from jhp.worker import main as worker_main
    from jhp.worker.handlers.integrations import HandlerContext, _handler_context
    from jhp.worker.registry import TaskContext

    services, wired = worker_env
    worker_environment(monkeypatch, wired)
    pipeline, tasks = worker_main.load_runtime(services.engine)
    assert isinstance(tasks.integrations, HandlerContext) and isinstance(tasks.cv_parser, CvParser)
    assert pipeline.integrations.services.engine is tasks.integrations.services.engine and isinstance(pipeline.cv_parser, CvParser)
    service = worker_main.build_service(services.engine, wired.config.data_dir, pipeline, tasks)
    assert service.runner is not None and service.queue.services is pipeline
    ctx = TaskContext(task_id=1, kind="fetch_url", engine=services.engine, clock=wired.clock.now, services=service.queue.services)
    assert _handler_context(ctx) is pipeline.integrations
    assert tasks.integrations.services.contacts is not None and tasks.integrations.scanner is not None


def test_complete_services_carry_the_same_task_dependencies(worker_env):
    _, wired = worker_env
    built = assemble_services(wired, scorer=Port(), ingest=Port())
    assert built.integrations is wired.integrations and built.cv_parser is wired.parser
    assert type(built.alerts).__name__ == "AlertsSourceImpl" and built.apollo is None  # Apollo is never called by the pipeline


def test_the_scan_step_and_detect_source_use_the_one_lazy_scanner_client(worker_env, monkeypatch, tmp_path):
    from jhp.sources.scan_step import SourceScanStage
    from jhp.sources.scanner_client import HttpScannerClient, ScannerError
    from jhp.worker.handlers.sources import _wired_scanner
    from jhp.worker.registry import TaskContext

    _, wired = worker_env
    built = assemble_services(wired, scorer=Port(), ingest=Port())
    assert isinstance(built.scan, SourceScanStage) and built.scan.scanner is wired.scanner and built.scan.store is wired.sources
    assert wired.integrations.scanner is wired.scanner
    ctx = TaskContext(task_id=1, kind="detect_source", engine=wired.engine, clock=wired.clock.now, services=built)
    assert _wired_scanner(ctx) is wired.scanner
    # Nothing is read at start; the token file is only needed when the scanner is first used, and never shows in the error.
    token_file = tmp_path / "scanner.token"
    monkeypatch.setenv("JHP_SCANNER_TOKEN_FILE", str(token_file))
    with pytest.raises(ScannerError) as missing:
        wired.scanner.fetch_posting("https://jobs.example.com/x")
    assert str(token_file) not in str(missing.value)
    token_file.write_text("b" * 64, encoding="ascii")
    monkeypatch.setenv("JHP_SCANNER_URL", "http://scanner:8080")
    assert isinstance(wired.scanner._get(), HttpScannerClient)
    wired.scanner.close()
