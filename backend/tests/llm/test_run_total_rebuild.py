"""The per-run cap survives a worker restart: a resumed run starts from what the ledger already holds for it."""
import pytest
from contracts import tables
from contracts.ports import LLMError
from sqlalchemy import insert

from jhp.pipeline.context import current_run_id, current_run_step_id
from tests.llm.helpers import FakeProvider, triage_result
from tests.llm.test_budget import one_call_estimate
from tests.llm.test_router import Harness

SPENT = 0.004


@pytest.fixture
def steps(engine):
    """Two runs with one step each: step 1 belongs to run 1, step 2 to run 2."""
    with engine.begin() as conn:
        for n in (1, 2):
            conn.execute(insert(tables.runs).values(id=n, trigger="manual", status="running", started_at="2026-12-17T09:00:00Z"))
            conn.execute(insert(tables.run_steps).values(id=n, run_id=n, name="triage", job_id=f"J-000{n}", kind="job", status="running"))


def router(engine, calls_allowed):
    """A new process: new router, new guard, same database."""
    est = one_call_estimate()
    caps = {"usd_per_run": SPENT * (calls_allowed - 1) + est.usd + 1e-6, "usd_per_day": 100, "usd_per_month": 100}
    return Harness(engine, FakeProvider(triage_result(cost=SPENT)), ai={"caps": caps})


def call(h, run_id, text):
    run_token, step_token = current_run_id.set(run_id), current_run_step_id.set(run_id)
    try:
        return h.call(untrusted_text=text, run_step_id=None)
    finally:
        current_run_id.reset(run_token)
        current_run_step_id.reset(step_token)


def test_a_resumed_run_does_not_get_a_fresh_run_cap(engine, steps):
    first = router(engine, calls_allowed=2)
    call(first, 1, "a")
    call(first, 1, "b")
    restarted = router(engine, calls_allowed=2)
    with pytest.raises(LLMError) as err:
        call(restarted, 1, "c")
    assert err.value.code == "budget_stopped" and "run spend cap" in str(err.value) and restarted.provider.requests == []


def test_the_rebuilt_total_is_counted_once_and_grows_with_new_calls(engine, steps):
    call(router(engine, 9), 1, "a")
    restarted = router(engine, calls_allowed=3)
    call(restarted, 1, "b")
    call(restarted, 1, "c")
    token = current_run_id.set(1)
    try:
        assert restarted.router.spender.guard.run_totals == (pytest.approx(3 * SPENT), 3 * 1100)
    finally:
        current_run_id.reset(token)
    with pytest.raises(LLMError):
        call(restarted, 1, "d")


def test_another_runs_spend_is_not_mixed_in(engine, steps):
    call(router(engine, 9), 1, "a")
    call(router(engine, calls_allowed=1), 2, "b")  # run 2 has spent nothing yet


def test_the_run_token_cap_is_rebuilt_too(engine, steps):
    call(router(engine, 9), 1, "a")
    restarted = router(engine, 9)
    est = one_call_estimate()
    caps = restarted.settings.settings.ai.caps.model_copy(update={"tokens_per_run": est.tokens + 500, "usd_per_run": 100})
    restarted.settings.update_section("ai", {"caps": caps.model_dump()})
    with pytest.raises(LLMError) as err:
        call(restarted, 1, "b")
    assert "run token cap" in str(err.value)
