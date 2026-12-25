"""Two properties of the worker's wiring that no other test noticed when they were removed (mutation testing)."""
import json

import pytest
from sqlalchemy import insert

from contracts import tables
from jhp.core.redaction import forget_all_secrets, redact
from jhp.llm.ledger import UsageLedger


def record(wired, usd=0.0, tokens=0, step=None):
    UsageLedger(wired.engine, wired.clock).record(run_step_id=step, provider="anthropic", model="m", tier="score", tokens_in=tokens,
                                                  tokens_out=0, tokens_cached=0, est_cost_usd=usd)


@pytest.mark.parametrize("cap,reason", [("usd_per_day", "day_usd"), ("tokens_per_day", "day_tokens"), ("usd_per_month", "month_usd")])
def test_the_pipeline_budget_stops_at_the_day_and_month_caps_even_for_a_run_that_spent_nothing(worker_env, cap, reason):
    _, wired = worker_env
    limits = {"usd_per_run": 50.0, "usd_per_day": 50.0, "usd_per_month": 500.0, "tokens_per_run": 10**6, "tokens_per_day": 10**6}
    limits[cap] = 1000 if cap.startswith("tokens") else 2.0
    wired.settings.update_section("ai", {"caps": limits})
    record(wired, usd=1.9, tokens=999)  # outside any run
    assert wired.budget.check(1).ok
    record(wired, usd=0.1, tokens=1)
    verdict = wired.budget.check(1)
    assert not verdict.ok and verdict.reason == reason


def test_the_pipeline_budget_stops_at_the_run_token_cap(worker_env):
    _, wired = worker_env
    with wired.engine.begin() as conn:
        conn.execute(insert(tables.runs).values(id=1, trigger="manual", status="running"))
        step = conn.execute(insert(tables.run_steps).values(run_id=1, name="evaluate", job_id="J-0001")).inserted_primary_key[0]
    record(wired, tokens=wired.settings.get().ai.caps.tokens_per_run, step=step)
    assert wired.budget.check(1).reason == "run_tokens"


def test_the_worker_registers_the_integration_secrets_for_redaction(worker_env):
    """The worker is its own process: what the api registered at its start is not known here."""
    from jhp.wiring import wire_worker

    _, wired = worker_env
    secret = "Shapeless-Refresh-Value-0451"
    with wired.engine.begin() as conn:
        conn.execute(insert(tables.integrations).values(name="gmail_oauth", config=json.dumps({"code_verifier": secret})))
    forget_all_secrets()
    try:
        assert secret in redact(f"google said {secret}")
        wire_worker(wired.engine, wired.config)
        assert secret not in redact(f"google said {secret}")
    finally:
        forget_all_secrets()
