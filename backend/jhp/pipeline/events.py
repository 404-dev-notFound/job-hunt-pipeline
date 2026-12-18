"""Server-sent events: the worker appends typed events to event_log, the api tails them.

The api and the worker are separate containers sharing only the database, so event_log (append-only for
everyone, contract SHARED_WRITERS) is the bus. Rows use action 'sse' and carry an SseEvent as JSON in `meta`;
the frame id is the row id, which makes `Last-Event-ID` resume exact. Events are built only from typed models
with ids, enums and numbers, so no secret, key, CV text or posting text can reach a frame.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta
from typing import Protocol

from pydantic import TypeAdapter
from sqlalchemy import Engine, delete, insert, literal_column, select

from contracts import tables
from contracts.api_models import SseEvent, SseFrame, SseHeartbeat
from jhp.pipeline.clock import to_iso

SSE_ACTION = "sse"
_EVENT: TypeAdapter = TypeAdapter(SseEvent)
BATCH = 200
POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0


class EventSink(Protocol):
    def emit(self, event: SseEvent) -> None: ...


class DbEventSink:
    def __init__(self, engine: Engine, now: Callable[[], datetime]) -> None:
        self.engine = engine
        self._now = now

    def emit(self, event: SseEvent) -> None:
        with self.engine.begin() as conn:
            conn.execute(insert(tables.event_log).values(
                ts=to_iso(self._now()), action=SSE_ACTION, object_type=event.type,
                object_id=str(getattr(event, "run_id", getattr(event, "job_id", getattr(event, "task_id", "")))),
                meta=event.model_dump_json()))

    def prune(self, now: datetime, keep_days: int) -> int:
        cutoff = to_iso(now - timedelta(days=keep_days))
        with self.engine.begin() as conn:
            result = conn.execute(delete(tables.event_log).where(
                tables.event_log.c.action == SSE_ACTION, tables.event_log.c.ts < cutoff))
        return result.rowcount


class NullEventSink:
    def emit(self, event: SseEvent) -> None:
        return None


class EventReader:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def latest_id(self) -> int:
        rowid = literal_column("rowid")
        with self.engine.connect() as conn:
            value = conn.execute(select(rowid).select_from(tables.event_log).where(
                tables.event_log.c.action == SSE_ACTION).order_by(rowid.desc()).limit(1)).scalar()
        return int(value or 0)

    def read_after(self, last_id: int, limit: int = BATCH) -> list[SseFrame]:
        rowid = literal_column("rowid")
        with self.engine.connect() as conn:
            rows = conn.execute(select(rowid.label("rid"), tables.event_log.c.meta).where(
                tables.event_log.c.action == SSE_ACTION, rowid > last_id).order_by(rowid).limit(limit)).all()
        frames: list[SseFrame] = []
        for row in rows:
            try:
                frames.append(SseFrame(id=row.rid, event=_EVENT.validate_python(json.loads(row.meta))))
            except ValueError:
                continue  # a row we cannot read is skipped, never streamed raw
        return frames


def encode_frame(frame: SseFrame) -> str:
    return f"id: {frame.id}\nevent: {frame.event.type}\ndata: {frame.model_dump_json()}\n\n"


async def stream_frames(reader: EventReader, last_id: int, now: Callable[[], datetime],
                        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, poll_s: float = POLL_SECONDS,
                        heartbeat_s: float = HEARTBEAT_SECONDS, max_loops: int | None = None) -> AsyncIterator[str]:
    """Yield SSE text frames after `last_id` forever (or `max_loops` polls in tests); heartbeat when idle."""
    cursor, idle, loops = last_id, 0.0, 0
    while max_loops is None or loops < max_loops:
        loops += 1
        frames = await asyncio.to_thread(reader.read_after, cursor)
        for frame in frames:
            cursor = frame.id
            idle = 0.0
            yield encode_frame(frame)
        if not frames:
            idle += poll_s
            if idle >= heartbeat_s:
                idle = 0.0
                yield encode_frame(SseFrame(id=cursor, event=SseHeartbeat(type="heartbeat", at=now())))
            await sleep(poll_s)
