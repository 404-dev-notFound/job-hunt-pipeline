"""Task queue runner over the `tasks` table (API routers insert queued rows, the worker runs them)."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, select, update

from contracts import tables
from contracts.api_models import SseTaskFinished
from contracts.models import TaskKind
from contracts.ports import LLMError
from jhp.db.engine import write_transaction
from jhp.pipeline.clock import to_iso
from jhp.pipeline.context import current_task_id
from jhp.pipeline.events import EventSink, NullEventSink
from jhp.pipeline.redact import error_detail
from jhp.worker.registry import HandlerRegistry, TaskContext, TaskFailed, invoke

log = logging.getLogger("jhp.worker")
TASK_TIMEOUT_S = 300.0
MAX_RESULT_BYTES = 64 * 1024


class TaskQueue:
    def __init__(self, engine: Engine, now: Callable[[], datetime], registry: HandlerRegistry, services: Any = None,
                 events: EventSink | None = None, timeout_s: float = TASK_TIMEOUT_S,
                 progress: Callable[[], None] | None = None) -> None:
        self.engine, self._now, self.registry, self.services = engine, now, registry, services
        self.events = events or NullEventSink()
        self.timeout_s = timeout_s
        self._progress = progress or (lambda: None)

    def recover(self) -> int:
        """At startup: a task left 'running' by a killed worker is failed, never silently re-run (may have side effects)."""
        with write_transaction(self.engine) as conn:
            result = conn.execute(update(tables.tasks).where(tables.tasks.c.status == "running").values(
                status="failed", error_code="interrupted", finished_at=to_iso(self._now())))
        return result.rowcount

    def _claim(self):
        t = tables.tasks
        with write_transaction(self.engine) as conn:
            row = conn.execute(select(t).where(t.c.status == "queued").order_by(t.c.id).limit(1)).first()
            if row is None:
                return None
            claimed = conn.execute(update(t).where(t.c.id == row.id, t.c.status == "queued").values(status="running"))
            return row if claimed.rowcount == 1 else None

    def _finish(self, task_id: int, status: str, result: dict | None, code: str | None) -> None:
        with write_transaction(self.engine) as conn:
            conn.execute(update(tables.tasks).where(tables.tasks.c.id == task_id).values(
                status=status, result=json.dumps(result) if result is not None else None,
                error_code=code[:60] if code else None, finished_at=to_iso(self._now())))

    async def run_next(self) -> int | None:
        row = self._claim()
        if row is None:
            return None
        self._progress()
        status, result, code = await self._execute(row)
        self._finish(row.id, status, result, code)
        try:
            self.events.emit(SseTaskFinished(type="task_finished", task_id=row.id, kind=TaskKind(row.kind), status=status))
        except ValueError:
            pass  # an unknown kind has no event type; the task row still shows the failure
        log.info("task finished", extra={"task_id": row.id, "kind": row.kind, "status": status, "code": code})
        return row.id

    async def _execute(self, row) -> tuple[str, dict | None, str | None]:
        handler = self.registry.get(row.kind)
        if handler is None:
            return "failed", None, "unknown_kind"
        try:
            payload = json.loads(row.payload or "{}")
        except ValueError:
            return "failed", None, "bad_payload"
        if not isinstance(payload, dict):
            return "failed", None, "bad_payload"
        ctx = TaskContext(row.id, row.kind, self.engine, self._now, self.services)
        token = current_task_id.set(row.id)
        try:
            result = await asyncio.wait_for(invoke(handler, ctx, payload), self.timeout_s)
        except asyncio.TimeoutError:
            return "failed", None, "timeout"
        except (LLMError, TaskFailed) as exc:
            return "failed", None, exc.code
        except Exception as exc:
            log.error("task handler failed", extra={"task_id": row.id, "kind": row.kind, "detail": error_detail(exc)})
            return "failed", None, type(exc).__name__
        finally:
            current_task_id.reset(token)
        return self._encode(result)

    @staticmethod
    def _encode(result: Any) -> tuple[str, dict | None, str | None]:
        if result is None:
            return "succeeded", None, None
        try:
            text = json.dumps(result)
        except (TypeError, ValueError):
            return "failed", None, "result_not_json"
        if not isinstance(result, dict):
            return "failed", None, "result_not_object"
        if len(text.encode("utf-8")) > MAX_RESULT_BYTES:
            return "failed", None, "result_too_large"
        return "succeeded", result, None

    async def drain(self, limit: int = 20) -> int:
        done = 0
        while done < limit and await self.run_next() is not None:
            done += 1
        return done
