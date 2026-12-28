"""The worker's tick: heartbeat-independent orchestration of scheduler, run supervisor, task queue, maintenance.

Single process, asyncio. A pipeline run executes as a background task so short tasks (key tests, exports) are
served while it works. A run found 'running' with no task of ours is a crashed run from a previous process and is
resumed (run_steps makes that idempotent). Shutdown gives the in-flight run a grace period, then cancels it; the
cancelled run stays 'running' and is resumed by the next process, exactly like a crash.
"""
from __future__ import annotations

import asyncio
import logging

from contracts.models import Run
from contracts.ports import Clock
from jhp.pipeline.redact import error_detail
from jhp.pipeline.runner import PipelineRunner
from jhp.pipeline.store import RunStore
from jhp.worker.loop import TaskQueue
from jhp.worker.maintenance import Maintenance
from jhp.worker.scheduler import Scheduler

log = logging.getLogger("jhp.worker")
SHUTDOWN_GRACE_S = 25.0


class WorkerService:
    def __init__(self, store: RunStore, clock: Clock, scheduler: Scheduler, queue: TaskQueue,
                 runner: PipelineRunner | None, maintenance: Maintenance, followups=None) -> None:
        self.store, self.clock, self.scheduler, self.queue = store, clock, scheduler, queue
        self.runner, self.maintenance = runner, maintenance
        self.followups = followups
        self._current: asyncio.Task | None = None
        self._warned_unwired = False
        self._recovered = False

    # ------------------------------------------------------------------ one tick

    async def tick(self) -> None:
        if not self._recovered:
            self.queue.recover()
            self._recovered = True
        await asyncio.to_thread(self._guarded, self.scheduler.tick)
        await self._supervise_runs()
        await self.queue.drain()
        if self.followups and self._current is None and self.store.active_run() is None:
            await self.followups.tick()
        await asyncio.to_thread(self._guarded, self._housekeeping)

    def _guarded(self, fn) -> None:
        try:
            fn()
        except Exception as exc:
            log.error("worker step failed", extra={"step": getattr(fn, "__name__", "step"), "detail": error_detail(exc)})

    def _housekeeping(self) -> None:
        if self._current is None and self.store.active_run() is None:
            for job in (self.maintenance.backup, self.maintenance.prune):  # one failing never stops the other
                self._guarded(job)

    async def _supervise_runs(self) -> None:
        if self._current is not None and self._current.done():
            self._current = None
        if self._current is not None:
            return
        if self.runner is None:
            if not self._warned_unwired and self.store.active_run() is not None:
                log.warning("pipeline services are not wired; queued runs wait")
                self._warned_unwired = True
            return
        crashed = self.store.running_runs()
        run = crashed[0] if crashed else self.store.claim_queued_run(self.clock.now())
        if run is not None:
            self._current = asyncio.create_task(self._execute(run), name=f"run-{run.id}")

    async def _execute(self, run: Run) -> None:
        try:
            await self.runner.execute(run)
        except Exception as exc:
            log.error("run crashed", extra={"run_id": run.id, "detail": error_detail(exc)})
            self.store.finish_run(run.id, "failed", self.clock.now(), notes=error_detail(exc))

    # ------------------------------------------------------------------ helpers

    async def settle(self) -> None:
        """Wait for the in-flight run (tests, one-shot use)."""
        if self._current is not None:
            await self._current

    async def tick_and_settle(self) -> None:
        await self.tick()
        await self.settle()

    async def shutdown(self, grace_s: float = SHUTDOWN_GRACE_S) -> None:
        task = self._current
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), grace_s)
        except asyncio.TimeoutError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            log.warning("run interrupted by shutdown; it will resume on the next start")
