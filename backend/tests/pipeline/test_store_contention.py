"""The api and the worker write runs, steps and tasks at the same time. A transaction that reads before it writes must
take the write lock first (BEGIN IMMEDIATE); a deferred one fails at once with 'database is locked'."""
import json
import threading
from datetime import datetime, timezone

import pytest
from sqlalchemy import event, insert, select

from contracts import tables
from jhp.db.engine import create_db_engine
from jhp.db.migrate import upgrade_database
from jhp.pipeline.store import RunActive, RunStore
from jhp.worker.loop import TaskQueue
from jhp.worker.maintenance import Maintenance
from jhp.worker.registry import HandlerRegistry

T0 = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)


@pytest.fixture
def path(tmp_path):
    engine = create_db_engine(tmp_path / "app.sqlite")
    upgrade_database(engine, tmp_path / "backups")
    engine.dispose()
    return tmp_path / "app.sqlite"


@pytest.fixture
def engine(path):
    made = create_db_engine(path)
    yield made
    made.dispose()


def together(count, work):
    """Run work(index) in `count` threads released at the same moment; returns results, exceptions included."""
    barrier, results = threading.Barrier(count), [None] * count

    def body(index):
        barrier.wait()
        try:
            results[index] = work(index)
        except Exception as exc:
            results[index] = exc

    threads = [threading.Thread(target=body, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def begins(engine):
    seen = []
    event.listen(engine, "before_cursor_execute", lambda c, cur, statement, *a: seen.append(statement) if statement.startswith("BEGIN") else None)
    return seen


def test_simultaneous_run_now_gives_one_run_and_a_clean_refusal_for_the_rest(path):
    """Before: OperationalError, a 500 instead of the 409."""
    engines = [create_db_engine(path) for _ in range(4)]
    stores = [RunStore(e) for e in engines]
    for _ in range(15):
        results = together(4, lambda i: stores[i].create_run("manual", False, T0))
        created = [r for r in results if isinstance(r, int)]
        assert len(created) == 1 and sum(isinstance(r, RunActive) for r in results) == 3, results
        stores[0].finish_run(created[0], "succeeded", T0)
    for engine in engines:
        engine.dispose()


def test_no_count_is_lost_or_refused_under_contention(path):
    engines = [create_db_engine(path) for _ in range(3)]
    stores = [RunStore(e) for e in engines]
    run_id = stores[0].create_run("manual", False, T0)

    def add(index):
        for _ in range(25):
            stores[index].add_counts(run_id, {"scanned": 1})

    assert together(3, add) == [None, None, None]
    assert stores[0].get_run(run_id).counts == {"scanned": 75}
    for engine in engines:
        engine.dispose()


def test_a_queued_run_and_a_queued_task_are_claimed_exactly_once(path):
    engines = [create_db_engine(path) for _ in range(3)]
    stores = [RunStore(e) for e in engines]
    queues = [TaskQueue(e, lambda: T0, HandlerRegistry()) for e in engines]
    for _ in range(10):
        run_id = stores[0].create_run("manual", False, T0)
        claims = together(3, lambda i: stores[i].claim_queued_run(T0))
        assert sorted(c.id for c in claims if c is not None) == [run_id], claims
        stores[0].finish_run(run_id, "succeeded", T0)
        with engines[0].begin() as conn:
            conn.execute(insert(tables.tasks).values(kind="export", payload="{}", status="queued", created_at="2026-12-09T06:00:00Z"))
        taken = together(3, lambda i: queues[i]._claim())
        assert len([t for t in taken if t is not None]) == 1 and not any(isinstance(t, Exception) for t in taken), taken
    for engine in engines:
        engine.dispose()


def test_every_write_of_the_store_the_task_queue_and_the_maintenance_takes_the_write_lock_first(engine, tmp_path):
    store, queue = RunStore(engine), TaskQueue(engine, lambda: T0, HandlerRegistry())
    run_id = store.create_run("manual", False, T0)
    step = store.begin_step(run_id, "scan", "", "stage", T0)
    writes = {
        "get_schedule": store.get_schedule, "set_next_run": lambda: store.set_next_run(T0), "set_last_run": lambda: store.set_last_run(T0),
        "record_slot": lambda: store.record_slot("schedule", T0, "skipped_missed", T0, "x"), "claim": lambda: store.claim_queued_run(T0),
        "counts": lambda: store.add_counts(run_id, {"a": 1}), "credits": lambda: store.add_apollo_credits(run_id, 1),
        "pending": lambda: store.add_pending_steps(run_id, "triage", ["J-0001"], "job"),
        "begin_step": lambda: store.begin_step(run_id, "scan", "", "stage", T0),
        "finish_step": lambda: store.finish_step(step.id, "succeeded", T0), "finish_run": lambda: store.finish_run(run_id, "succeeded", T0),
        "recover": queue.recover, "claim_task": queue._claim, "finish_task": lambda: queue._finish(1, "failed", None, "x"),
    }
    seen = begins(engine)
    for name, write in writes.items():
        seen.clear()
        write()
        assert seen == ["BEGIN IMMEDIATE"], name
    seen.clear()
    Maintenance(engine, lambda: T0, tmp_path).prune()
    assert seen[0] == "BEGIN IMMEDIATE"
    with engine.connect() as conn:
        assert json.loads(conn.execute(select(tables.runs.c.counts).where(tables.runs.c.id == run_id)).scalar()) == {"a": 1}
