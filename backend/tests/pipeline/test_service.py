import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import insert, select

from contracts import tables
from contracts.api_models import ScheduleUpdate
from contracts.models import TaskKind
from jhp.pipeline.runner import PipelineRunner
from jhp.worker.loop import TaskQueue
from jhp.worker.maintenance import Maintenance
from jhp.worker.registry import HandlerRegistry
from jhp.worker.scheduler import Scheduler
from jhp.worker.service import WorkerService
from tests.pipeline.fakes import SimulatedCrash
from tests.pipeline.harness import make_harness

UTC = timezone.utc


def build(h, engine, clock, tmp_path, handlers=None, services=True):
    registry = HandlerRegistry(handlers=handlers or {})
    svc = h.svc if services else None
    return WorkerService(
        store=h.store, clock=clock, scheduler=Scheduler(h.store, clock, h.svc.settings),
        queue=TaskQueue(engine, clock.now, registry, services=svc),
        runner=PipelineRunner(h.svc, h.store) if services else None,
        maintenance=Maintenance(engine, clock.now, tmp_path / "data"))


def statuses(engine):
    with engine.connect() as conn:
        return {r.job_id: r.status for r in conn.execute(select(tables.jobs.c.job_id, tables.jobs.c.status))}


def tick(service):
    return asyncio.run(service.tick_and_settle())


def test_queued_run_is_executed_and_jobs_become_ready(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    h.jobs.add_job("J-0001")
    service = build(h, engine, clock, tmp_path)
    run_id = h.store.create_run("manual", False, clock.now())
    tick(service)
    assert h.store.get_run(run_id).status == "succeeded" and statuses(engine) == {"J-0001": "Ready to review"}


def test_scheduled_slot_through_the_whole_service(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    h.jobs.add_job("J-0001")
    start = datetime(2026, 12, 9, 6, 0, tzinfo=UTC)
    clock.set(start)
    h.store.save_schedule(ScheduleUpdate(slot_times=["13:30"], tz="Asia/Dubai", enabled=True), start)
    service = build(h, engine, clock, tmp_path)
    tick(service)
    assert h.store.list_runs(5, 0) == []
    clock.set(datetime(2026, 12, 9, 9, 31, tzinfo=UTC))
    tick(service)
    run = h.store.list_runs(5, 0)[0]
    assert run.trigger == "schedule" and run.status == "succeeded"
    assert h.store.get_schedule().last_run_at is not None


def test_crashed_run_is_resumed_on_the_next_tick_without_double_prepare(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    for n in (1, 2):
        h.jobs.add_job(f"J-000{n}")
    h.cv.crash_on = "J-0002"
    service = build(h, engine, clock, tmp_path)
    run_id = h.store.create_run("manual", False, clock.now())
    with pytest.raises(SimulatedCrash):
        tick(service)
    assert h.store.get_run(run_id).status == "running"
    h.cv.crash_on = None
    restarted = build(h, engine, clock, tmp_path)  # a new process
    tick(restarted)
    assert h.store.get_run(run_id).status == "succeeded" and sorted(h.cv.built) == ["J-0001", "J-0002"]


def test_unexpected_runner_error_fails_the_run_not_the_worker(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    service = build(h, engine, clock, tmp_path)

    async def explode(run):
        raise RuntimeError("bug with sk-ant-api03-LEAKLEAKLEAKLEAK")

    service.runner.execute = explode
    run_id = h.store.create_run("manual", False, clock.now())
    tick(service)
    run = h.store.get_run(run_id)
    assert run.status == "failed" and "sk-ant" not in (run.notes or "") and h.store.active_run() is None


def test_tasks_run_while_a_long_run_is_in_flight(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    h.jobs.add_job("J-0001")
    gate = {}

    async def slow_triage(job_id):
        gate["started"].set()
        await asyncio.wait_for(gate["release"].wait(), 5)
        return await real(job_id)

    real = h.scorer.triage
    h.scorer.triage = slow_triage
    done = []
    service = build(h, engine, clock, tmp_path, handlers={TaskKind.EXPORT: lambda p: done.append(1)})

    async def scenario():
        gate["started"], gate["release"] = asyncio.Event(), asyncio.Event()
        h.store.create_run("manual", False, clock.now())
        with engine.begin() as conn:
            conn.execute(insert(tables.tasks).values(kind="export", payload="{}", created_at="2026-12-09T06:00:00Z"))
        await service.tick()
        await asyncio.wait_for(gate["started"].wait(), 5)
        await service.tick()  # the run is mid-flight; the task still gets served
        assert done == [1] and h.store.active_run().status == "running"
        gate["release"].set()
        await service.settle()

    asyncio.run(scenario())
    assert h.store.list_runs(1, 0)[0].status == "succeeded"


def test_without_wiring_runs_stay_queued_but_tasks_and_schedule_still_work(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    service = build(h, engine, clock, tmp_path, handlers={TaskKind.EXPORT: lambda p: {"ok": 1}}, services=False)
    run_id = h.store.create_run("manual", False, clock.now())
    with engine.begin() as conn:
        conn.execute(insert(tables.tasks).values(kind="export", payload="{}", created_at="2026-12-09T06:00:00Z"))
    tick(service)
    assert h.store.get_run(run_id).status == "queued"
    with engine.connect() as conn:
        assert conn.execute(select(tables.tasks.c.status)).scalar() == "succeeded"


def test_shutdown_cancels_the_in_flight_run_and_leaves_it_resumable(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    h.jobs.add_job("J-0001")
    started = {}

    async def hang(job_id):
        started["e"].set()
        await asyncio.sleep(30)

    h.scorer.triage = hang
    service = build(h, engine, clock, tmp_path)

    async def scenario():
        started["e"] = asyncio.Event()
        run_id = h.store.create_run("manual", False, clock.now())
        await service.tick()
        await asyncio.wait_for(started["e"].wait(), 5)
        await service.shutdown(grace_s=0.05)
        return run_id

    run_id = asyncio.run(scenario())
    assert h.store.get_run(run_id).status == "running"  # resumed by the next process
    assert h.store.get_run(run_id).finished_at is None


def test_daily_maintenance_runs_once_when_idle(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path)
    service = build(h, engine, clock, tmp_path)
    tick(service)
    tick(service)
    assert [p.name for p in (tmp_path / "data" / "backups").iterdir()] == ["app-20261209.sqlite"]
