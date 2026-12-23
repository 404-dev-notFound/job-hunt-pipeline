import asyncio
import logging

from sqlalchemy import insert, select

from contracts import tables
from jhp.pipeline.engine import make_engine
from jhp.worker import main as worker_main
from tests.pipeline.harness import make_harness


def test_load_services_without_wiring_returns_none(engine, caplog, monkeypatch):
    import importlib

    def missing(name):
        raise ModuleNotFoundError("No module named 'jhp.wiring'", name="jhp.wiring")

    monkeypatch.setattr(importlib, "import_module", missing)
    with caplog.at_level(logging.WARNING, logger="jhp.worker"):
        assert worker_main.load_services(engine) is None
    assert "not available" in caplog.text


def test_serve_beats_runs_a_task_and_stops(tmp_path, engine):
    with engine.begin() as conn:
        conn.execute(insert(tables.tasks).values(kind="dry_run", payload="{}", created_at="2026-12-09T06:00:00Z"))
    service = worker_main.build_service(engine, tmp_path)
    worker = worker_main.Worker(heartbeat=tmp_path / "hb", tick=0.01)
    assert asyncio.run(worker_main.serve(worker, service, max_ticks=2)) == 2
    assert worker_main.heartbeat_is_fresh(tmp_path / "hb")
    with engine.connect() as conn:
        assert conn.execute(select(tables.tasks.c.status)).scalar() == "succeeded"
        assert conn.execute(select(tables.runs.c.status)).scalar() == "queued"  # unwired: the run waits


def test_serve_survives_a_tick_that_raises(tmp_path, engine):
    class Broken:
        async def tick(self):
            raise RuntimeError("no such table")

        async def shutdown(self):
            return None

    worker = worker_main.Worker(heartbeat=tmp_path / "hb", tick=0.01)
    assert asyncio.run(worker_main.serve(worker, Broken(), max_ticks=2)) == 2


def test_build_service_with_services_wires_the_runner(tmp_path, engine, clock):
    h = make_harness(engine, clock, tmp_path)
    service = worker_main.build_service(engine, tmp_path, h.svc)
    assert service.runner is not None


def test_make_engine_applies_the_contract_pragmas(tmp_path):
    engine = make_engine(tmp_path / "x.sqlite")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000
    engine.dispose()
