"""Worker entry point: schedule loop, run supervisor and task queue in one process (WP6).

The heartbeat file lets the compose healthcheck tell a live worker from a hung one without opening any port.
Real service implementations are bound by `jhp.wiring.build_services(engine)` (WP11). While a pipeline port is
unbound the worker still serves the schedule, the task queue and the heartbeat; queued runs wait.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Engine

from jhp.db.engine import create_db_engine, database_path
from jhp.pipeline.clock import SystemClock
from jhp.pipeline.events import DbEventSink
from jhp.pipeline.runner import PipelineRunner
from jhp.pipeline.services import Services
from jhp.pipeline.store import RunStore
from jhp.worker.heartbeat import HEARTBEAT, TICK_SECONDS, heartbeat_is_fresh
from jhp.worker.logsetup import configure_logging
from jhp.worker.loop import TASK_TIMEOUT_S, TaskQueue
from jhp.worker.maintenance import Maintenance
from jhp.worker.registry import load_handlers
from jhp.worker.scheduler import Scheduler
from jhp.worker.service import WorkerService

log = logging.getLogger("jhp.worker")
BEAT_SECONDS = 10.0
STUCK_AFTER_S = TASK_TIMEOUT_S + 60  # a task is cancelled at TASK_TIMEOUT_S, so a longer silence is a hang


class Worker:
    def __init__(self, heartbeat: Path = HEARTBEAT, tick: float = TICK_SECONDS, beat_every: float = BEAT_SECONDS,
                 stuck_after: float = STUCK_AFTER_S) -> None:
        self.heartbeat = heartbeat
        self.tick = tick
        self.beat_every = beat_every
        self.stuck_after = stuck_after
        self.running = True
        self._progress_at = time.monotonic()

    def stop(self, *_: object) -> None:
        self.running = False

    def beat(self) -> None:
        self.heartbeat.write_text(str(int(time.time())), encoding="ascii")

    def progress(self) -> None:
        self._progress_at = time.monotonic()

    async def beat_while_progressing(self) -> None:
        """Runs beside a tick: one task may wait 180 s for a model, twice as long as a heartbeat stays fresh. A tick
        that reports no progress for `stuck_after` stops the beat, so a hung worker still turns unhealthy."""
        while time.monotonic() - self._progress_at <= self.stuck_after:
            self.beat()
            await asyncio.sleep(self.beat_every)

    def run(self, max_ticks: int | None = None) -> int:
        ticks = 0
        while self.running and (max_ticks is None or ticks < max_ticks):
            self.beat()
            ticks += 1
            deadline = time.monotonic() + self.tick
            while self.running and time.monotonic() < deadline and (max_ticks is None or ticks < max_ticks):
                time.sleep(min(1.0, self.tick))
        return ticks


def build_engine(path: Path) -> Engine:
    """The worker's engine: WP1's (parameters hidden in errors, explicit BEGIN control). Maintenance and every task are
    written for it (backups run on the raw driver connection because VACUUM cannot run inside a transaction)."""
    return create_db_engine(path)


def load_services(engine: Engine) -> Services | None:
    try:
        wiring = importlib.import_module("jhp.wiring")
    except ModuleNotFoundError as exc:
        if exc.name != "jhp.wiring":
            raise
        log.warning("jhp.wiring is not available; pipeline runs are disabled")
        return None
    return wiring.build_services(engine)


def load_runtime(engine: Engine) -> tuple[Services | None, object | None]:
    """(pipeline Services or None, the services task handlers read). Without jhp.wiring: (None, None)."""
    try:
        wiring = importlib.import_module("jhp.wiring")
    except ModuleNotFoundError as exc:
        if exc.name != "jhp.wiring":
            raise
        log.warning("jhp.wiring is not available; pipeline runs are disabled")
        return None, None
    return wiring.build_runtime(engine)


def build_service(engine: Engine, data_dir: Path, services: Services | None = None, task_services: object | None = None,
                  progress: Callable[[], None] | None = None) -> WorkerService:
    clock = SystemClock()
    store = RunStore(engine)
    events = services.events if services is not None else DbEventSink(engine, clock.now)
    queue = TaskQueue(engine, clock.now, load_handlers(), services=services if services is not None else task_services, events=events,
                      progress=progress)
    settings = services.settings if services is not None else _SettingsUnavailable()
    return WorkerService(
        store=store, clock=clock, scheduler=Scheduler(store, clock, settings), queue=queue,
        runner=PipelineRunner(services, store) if services is not None else None,
        maintenance=Maintenance(engine, clock.now, data_dir), followups=services.followups if services else None)


class _SettingsUnavailable:
    """Stand-in SettingsRepo before wiring: reads the defaults (AI status untested = not blocking)."""

    def get(self):
        from contracts.models import Settings

        return Settings()


async def serve(worker: Worker, service: WorkerService, max_ticks: int | None = None) -> int:
    ticks = 0
    while worker.running and (max_ticks is None or ticks < max_ticks):
        worker.beat()
        worker.progress()
        beating = asyncio.create_task(worker.beat_while_progressing(), name="heartbeat")
        try:
            await service.tick()
        except Exception as exc:  # e.g. the database is not migrated yet: keep the heartbeat, try again next tick
            log.error("worker tick failed", extra={"error": type(exc).__name__})
        finally:
            beating.cancel()
            await asyncio.gather(beating, return_exceptions=True)
        ticks += 1
        waited = 0.0
        while worker.running and waited < worker.tick and (max_ticks is None or ticks < max_ticks):
            await asyncio.sleep(min(1.0, worker.tick))
            waited += 1.0
            worker.beat()
    await service.shutdown()
    return ticks


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--healthcheck"]:  # kept for older compose files; compose.yaml runs the light jhp.worker.heartbeat
        return 0 if heartbeat_is_fresh(HEARTBEAT) else 1
    configure_logging()
    worker = Worker()
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    path = database_path()
    engine = build_engine(path)
    services, task_services = load_runtime(engine)
    service = build_service(engine, path.parent, services, task_services, progress=worker.progress)
    asyncio.run(serve(worker, service))
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
