"""The worker's composition root binds real implementations (no doubles) and fails closed when a port is missing."""
import logging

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


def test_every_task_kind_the_product_queues_has_exactly_one_handler(worker_env):
    registry = load_handlers()
    assert registry.errors == []
    for kind in (TaskKind.TEST_AI_KEY, TaskKind.PROPOSE_TEMPLATE, TaskKind.RUN_NOW, TaskKind.DRY_RUN, TaskKind.EXPORT,
                 TaskKind.DELETE_EVERYTHING):
        assert kind in registry.handlers, kind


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
        assert assemble_services(wired, scorer=Port(), ingest=Port(), cv=None, drafts=Port()) is None
    assert "cv" in caplog.text and "scorer" not in caplog.text


def test_all_ports_bound_gives_services_over_the_real_repositories(worker_env):
    services, wired = worker_env
    built = assemble_services(wired, scorer=Port(), ingest=Port(), cv=Port(), drafts=Port())
    assert isinstance(built, Services)
    assert built.budget is wired.budget and isinstance(built.budget, BudgetPort)
    assert built.settings is wired.settings and built.engine is wired.engine
    assert type(built.jobs).__name__ == "SqlJobsRepo" and type(built.reads).__name__ == "SqlPipelineReads"
    assert type(built.events).__name__ == "DbEventSink" and built.workspace == wired.config.workspace_dir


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


def test_build_services_without_the_other_packages_waits_instead_of_failing(worker_env, monkeypatch):
    services, wired = worker_env
    from jhp.worker import main as worker_main

    for name, value in (("JHP_DATA_DIR", str(wired.config.data_dir)), ("JHP_SECRETS_DIR", str(wired.config.secrets_dir)),
                        ("JHP_WORKSPACE_DIR", str(wired.config.workspace_dir)), ("JHP_ENV", "test")):
        monkeypatch.setenv(name, value)
    assert worker_main.load_services(services.engine) is None
