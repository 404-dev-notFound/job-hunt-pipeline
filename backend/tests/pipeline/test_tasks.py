import asyncio
import json
import sys
import types

import pytest
from sqlalchemy import insert, select

from contracts import tables
from contracts.models import TaskKind
from contracts.ports import LLMError
from jhp.pipeline.events import EventReader, DbEventSink
from jhp.pipeline.store import RunStore
from jhp.worker import handlers as handlers_package
from jhp.worker.loop import TaskQueue
from jhp.worker.registry import HandlerRegistry, TaskContext, TaskFailed, load_handlers


def add_task(engine, kind, payload="{}", status="queued"):
    with engine.begin() as conn:
        return conn.execute(insert(tables.tasks).values(kind=kind, payload=payload, status=status,
                                                        created_at="2026-12-09T06:00:00Z")).inserted_primary_key[0]


def get_task(engine, task_id):
    with engine.connect() as conn:
        return conn.execute(select(tables.tasks).where(tables.tasks.c.id == task_id)).one()


def queue_with(engine, clock, handlers, **kw):
    registry = HandlerRegistry(handlers=handlers)
    return TaskQueue(engine, clock.now, registry, events=DbEventSink(engine, clock.now), **kw)


def test_handler_discovery_loads_wp6_handlers_from_the_package():
    registry = load_handlers()
    assert TaskKind.RUN_NOW in registry.handlers and TaskKind.DRY_RUN in registry.handlers
    assert registry.errors == []


def make_package(tmp_path, monkeypatch, modules: dict[str, str]):
    root = tmp_path / "fake_handlers"
    root.mkdir()
    (root / "__init__.py").write_text("", encoding="utf-8")
    for name, source in modules.items():
        (root / f"{name}.py").write_text(source, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    for key in [k for k in sys.modules if k.startswith("fake_handlers")]:
        del sys.modules[key]
    return __import__("fake_handlers")


def test_other_packages_drop_modules_into_the_folder_and_are_loaded(tmp_path, monkeypatch):
    package = make_package(tmp_path, monkeypatch, {
        "ai": "from contracts.models import TaskKind\nasync def t(payload): return {'ok': True}\nHANDLERS = {TaskKind.TEST_AI_KEY: t}\n",
        "cv": "from contracts.models import TaskKind\ndef p(ctx, payload): return None\nHANDLERS = {TaskKind.PARSE_CV: p}\n",
        "helpers": "X = 1\n",
    })
    registry = load_handlers(package)
    assert set(registry.handlers) == {TaskKind.TEST_AI_KEY, TaskKind.PARSE_CV} and registry.errors == []


def test_broken_duplicate_and_malformed_modules_are_reported_not_fatal(tmp_path, monkeypatch):
    package = make_package(tmp_path, monkeypatch, {
        "a_first": "from contracts.models import TaskKind\nHANDLERS = {TaskKind.EXPORT: lambda p: None}\n",
        "b_dupe": "from contracts.models import TaskKind\nHANDLERS = {TaskKind.EXPORT: lambda p: None}\n",
        "c_broken": "raise RuntimeError('boom')\n",
        "d_notdict": "HANDLERS = [1]\n",
        "e_badkind": "HANDLERS = {'nope': lambda p: None, 'parse_cv': 5}\n",
    })
    registry = load_handlers(package)
    assert list(registry.handlers) == [TaskKind.EXPORT] and registry.owners[TaskKind.EXPORT].endswith("a_first")
    text = " | ".join(registry.errors)
    for needle in ("already handled", "import failed", "must be a dict", "unknown task kind", "not callable"):
        assert needle in text


def test_unknown_kind_task_is_failed(engine, clock):
    task_id = add_task(engine, "no_such_kind")
    queue = queue_with(engine, clock, {})
    assert asyncio.run(queue.run_next()) == task_id
    row = get_task(engine, task_id)
    assert (row.status, row.error_code) == ("failed", "unknown_kind") and row.finished_at


def test_known_kind_without_handler_is_failed_unknown_kind(engine, clock):
    task_id = add_task(engine, "export")
    asyncio.run(queue_with(engine, clock, {}).run_next())
    assert get_task(engine, task_id).error_code == "unknown_kind"


@pytest.mark.parametrize("handler", [
    lambda: {"n": 1}, lambda payload: {"n": payload["x"]}, lambda ctx, payload: {"n": payload["x"], "t": ctx.kind}])
def test_handler_signatures_are_supported(engine, clock, handler):
    task_id = add_task(engine, "export", json.dumps({"x": 1}))
    asyncio.run(queue_with(engine, clock, {TaskKind.EXPORT: handler}).run_next())
    row = get_task(engine, task_id)
    assert row.status == "succeeded" and json.loads(row.result)["n"] in (1,)


def test_async_handler_result_error_codes_and_events(engine, clock):
    async def ok(ctx, payload):
        return {"done": ctx.task_id}

    async def llm(payload):
        raise LLMError("invalid_key", "sk-ant-api03-LEAKLEAKLEAKLEAK")

    async def custom(payload):
        raise TaskFailed("my_code")

    async def boom(payload):
        raise ValueError("secret=abc123abc123")

    queue = queue_with(engine, clock, {TaskKind.EXPORT: ok, TaskKind.TEST_AI_KEY: llm, TaskKind.FETCH_URL: custom,
                                       TaskKind.PARSE_CV: boom})
    ids = [add_task(engine, k) for k in ("export", "test_ai_key", "fetch_url", "parse_cv")]
    assert asyncio.run(queue.drain()) == 4
    rows = [get_task(engine, i) for i in ids]
    assert [(r.status, r.error_code) for r in rows] == [
        ("succeeded", None), ("failed", "invalid_key"), ("failed", "my_code"), ("failed", "ValueError")]
    assert json.loads(rows[0].result) == {"done": ids[0]}
    frames = EventReader(engine).read_after(0)
    assert [f.event.status for f in frames] == ["succeeded", "failed", "failed", "failed"]
    assert "sk-ant" not in str([tuple(r) for r in rows])


def test_timeout_bad_payload_and_bad_results_fail_cleanly(engine, clock):
    async def slow(payload):
        await asyncio.sleep(5)

    queue = queue_with(engine, clock, {TaskKind.EXPORT: slow, TaskKind.PARSE_CV: lambda p: [1],
                                       TaskKind.FETCH_URL: lambda p: {"x": "y" * 70_000},
                                       TaskKind.DRY_RUN: lambda p: {"f": object()}}, timeout_s=0.05)
    a, b, c, d, e = (add_task(engine, "export"), add_task(engine, "parse_cv"), add_task(engine, "fetch_url"),
                     add_task(engine, "dry_run"), add_task(engine, "export", "[1]"))
    asyncio.run(queue.drain())
    codes = [get_task(engine, i).error_code for i in (a, b, c, d, e)]
    assert codes == ["timeout", "result_not_object", "result_too_large", "result_not_json", "bad_payload"]


def test_tasks_run_in_order_and_each_only_once(engine, clock):
    calls = []
    queue = queue_with(engine, clock, {TaskKind.EXPORT: lambda p: calls.append(p["n"])})
    for n in (1, 2, 3):
        add_task(engine, "export", json.dumps({"n": n}))
    asyncio.run(queue.drain())
    asyncio.run(queue.drain())
    assert calls == [1, 2, 3]


def test_recover_fails_tasks_left_running_by_a_crash(engine, clock):
    stuck = add_task(engine, "export", status="running")
    queue = queue_with(engine, clock, {TaskKind.EXPORT: lambda p: None})
    assert queue.recover() == 1
    row = get_task(engine, stuck)
    assert (row.status, row.error_code) == ("failed", "interrupted")
    assert asyncio.run(queue.run_next()) is None


def test_run_now_and_dry_run_handlers_queue_runs_and_refuse_a_second(engine, clock):
    registry = load_handlers(handlers_package)
    queue = TaskQueue(engine, clock.now, registry)
    first = add_task(engine, "dry_run", json.dumps({"trigger": "onboarding"}))
    second = add_task(engine, "run_now")
    asyncio.run(queue.drain())
    run = RunStore(engine).active_run()
    assert run.dry_run is True and run.trigger == "onboarding" and json.loads(get_task(engine, first).result) == {"run_id": run.id}
    assert get_task(engine, second).error_code == "run_active"


def test_run_now_rejects_unknown_trigger(engine, clock):
    task_id = add_task(engine, "run_now", json.dumps({"trigger": "schedule"}))
    asyncio.run(TaskQueue(engine, clock.now, load_handlers()).drain())
    assert get_task(engine, task_id).error_code == "bad_trigger"


def test_task_context_carries_services(engine, clock):
    seen = []
    queue = queue_with(engine, clock, {TaskKind.EXPORT: lambda ctx, payload: seen.append(ctx.services)}, services="svc")
    add_task(engine, "export")
    asyncio.run(queue.drain())
    assert seen == ["svc"] and isinstance(TaskContext(1, "x", engine, clock.now), TaskContext) and types
