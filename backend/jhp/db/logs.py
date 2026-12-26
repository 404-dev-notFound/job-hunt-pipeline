"""Append-only logs and the task queue the api writes to (network_log, event_log, tasks).

The api never makes outbound calls; it queues work as `tasks` rows that the worker runs (WP6).
Only the INSERT-only column sets of contracts.tables.SHARED_WRITERS are written here.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, exists, func, insert, or_, select

from contracts import tables
from contracts.api_models import NetworkLogEntry
from contracts.models import TaskKind
from jhp.db._time import parse_ts, to_text, utc_now
from jhp.db.engine import read_connection, write_transaction

MAX_PAYLOAD_BYTES = 64 * 1024
SECOND_CHARS = 19  # len("2026-12-26T10:00:00")


class EventLog:
    def __init__(self, engine: Engine, now=utc_now) -> None:
        self._engine = engine
        self._now = now

    def append(self, action: str, object_type: str, object_id: str | None = None, meta: dict[str, Any] | None = None) -> None:
        """Record an action. `meta` must never hold secret values or CV text; callers pass ids and names only."""
        with write_transaction(self._engine) as conn:
            conn.execute(insert(tables.event_log).values(
                ts=to_text(self._now()), action=action, object_type=object_type, object_id=object_id,
                meta=json.dumps(meta) if meta else None))


class TaskQueue:
    def __init__(self, engine: Engine, now=utc_now) -> None:
        self._engine = engine
        self._now = now

    def enqueue(self, kind: TaskKind, payload: dict[str, Any] | None = None) -> int:
        text = json.dumps(payload or {}, separators=(",", ":"))
        if len(text.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            raise ValueError("task payload is too large")
        with write_transaction(self._engine) as conn:
            result = conn.execute(insert(tables.tasks).values(kind=kind.value, payload=text, created_at=to_text(self._now())))
            return int(result.inserted_primary_key[0])


    def enqueue_unique(self, kind: TaskKind) -> int:
        """Queue `kind` unless one is already queued or running; returns the new or the existing task id."""
        with write_transaction(self._engine) as conn:
            active = conn.execute(select(tables.tasks.c.id).where(
                tables.tasks.c.kind == kind.value, tables.tasks.c.status.in_(("queued", "running"))).limit(1)).first()
            if active:
                return int(active.id)
            result = conn.execute(insert(tables.tasks).values(kind=kind.value, payload="{}", created_at=to_text(self._now())))
            return int(result.inserted_primary_key[0])


def _during_a_run(ts):
    """SQL: some run was working at `ts`. The first 19 characters are the UTC second; what follows is `Z` or `+00:00`."""
    r = tables.runs
    second = func.substr(ts, 1, SECOND_CHARS)
    return exists().where(func.substr(r.c.started_at, 1, SECOND_CHARS) <= second,
                          or_(r.c.status == "running", func.substr(r.c.finished_at, 1, SECOND_CHARS) >= second))


class NetworkLog:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def append(self, ts: datetime, component: str, host: str, purpose: str, status: str | None, nbytes: int | None) -> None:
        with write_transaction(self._engine) as conn:
            conn.execute(insert(tables.network_log).values(
                ts=to_text(ts), component=component, host=host, purpose=purpose, status=status, bytes=nbytes))

    def list(self, limit: int = 200, before: datetime | None = None, outside_runs: bool = False) -> list[NetworkLogEntry]:
        """Newest first. `outside_runs` leaves out what a pipeline run did (GET /api/runs/{id}/network lists that per run)."""
        stmt = select(tables.network_log).order_by(tables.network_log.c.ts.desc()).limit(limit)
        if before is not None:
            stmt = stmt.where(tables.network_log.c.ts < to_text(before))
        if outside_runs:
            stmt = stmt.where(~_during_a_run(tables.network_log.c.ts))
        with read_connection(self._engine) as conn:
            rows = conn.execute(stmt).all()
        entries = []
        for r in rows:
            try:
                entries.append(NetworkLogEntry(ts=parse_ts(r.ts), component=r.component, host=r.host, purpose=r.purpose,
                                               status=r.status or "", bytes=r.bytes or 0))
            except ValidationError:
                continue  # a row that cannot be shown as host-only is skipped, never echoed
        return entries
