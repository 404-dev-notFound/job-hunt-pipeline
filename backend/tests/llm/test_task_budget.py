"""Spend outside a run (key tests, CV parsing, template proposals): the per-run caps apply to each task, and the day and
month caps to all of them. It used to be one tally that only a worker restart cleared."""
import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import insert

from contracts import tables
from contracts.models import TaskKind
from contracts.ports import LLMError
from jhp.pipeline.context import current_run_id, current_task_id
from jhp.worker.loop import TaskQueue
from jhp.worker.registry import HandlerRegistry
from tests.llm.helpers import FakeProvider, make_request, triage_result
from tests.llm.test_router import Harness

ONE_CALL_FITS = {"tokens_per_run": 6_000, "tokens_per_day": 10**9, "usd_per_run": 100, "usd_per_day": 100, "usd_per_month": 100}
SPENDS = triage_result(tokens_in=4000, tokens_out=1000)


def worker_queue(engine, router, calls_per_task=1):
    async def parse(ctx, payload):
        for n in range(calls_per_task):
            await router.complete(make_request(untrusted_text=f"task {ctx.task_id} call {n}"))

    return TaskQueue(engine, lambda: datetime(2026, 12, 17, 10, tzinfo=timezone.utc), HandlerRegistry(handlers={TaskKind.PARSE_CV: parse}))


def add_tasks(engine, count):
    with engine.begin() as conn:
        conn.execute(insert(tables.tasks), [{"kind": "parse_cv", "payload": "{}", "status": "queued", "created_at": "2026-12-17T10:00:00Z"}] * count)


def outcomes(engine):
    with engine.connect() as conn:
        return [(r.status, r.error_code) for r in conn.execute(tables.tasks.select().order_by(tables.tasks.c.id))]


def test_each_task_gets_the_run_cap_again(engine):
    h = Harness(engine, FakeProvider(SPENDS), ai={"caps": ONE_CALL_FITS})
    add_tasks(engine, 4)
    asyncio.run(worker_queue(engine, h.router).drain())
    assert outcomes(engine) == [("succeeded", None)] * 4


def test_one_task_cannot_exceed_the_run_cap(engine):
    h = Harness(engine, FakeProvider(SPENDS), ai={"caps": ONE_CALL_FITS})
    add_tasks(engine, 2)
    asyncio.run(worker_queue(engine, h.router, calls_per_task=2).drain())
    assert outcomes(engine) == [("failed", "budget_stopped")] * 2 and len(h.provider.requests) == 2


def test_the_day_cap_still_stops_tasks(engine):
    h = Harness(engine, FakeProvider(SPENDS), ai={"caps": {**ONE_CALL_FITS, "tokens_per_day": 12_000}})
    add_tasks(engine, 4)
    asyncio.run(worker_queue(engine, h.router).drain())
    assert [s for s, _ in outcomes(engine)] == ["succeeded", "succeeded", "failed", "failed"]


def test_a_task_never_clears_the_tally_of_a_run(engine):
    h = Harness(engine, FakeProvider(SPENDS), ai={"caps": ONE_CALL_FITS})
    run_token = current_run_id.set(5)
    try:
        h.call(untrusted_text="a")
        task_token = current_task_id.set(1)
        try:
            with pytest.raises(LLMError):
                h.call(untrusted_text="b")
        finally:
            current_task_id.reset(task_token)
    finally:
        current_run_id.reset(run_token)


def test_the_task_id_is_gone_after_the_task(engine):
    seen = []

    def handler(ctx, payload):
        seen.append(current_task_id.get())
        raise RuntimeError("boom")

    add_tasks(engine, 1)

    async def scenario():
        await TaskQueue(engine, lambda: datetime.now(timezone.utc), HandlerRegistry(handlers={TaskKind.PARSE_CV: handler})).drain()
        return current_task_id.get()

    assert asyncio.run(scenario()) is None and seen == [1]
