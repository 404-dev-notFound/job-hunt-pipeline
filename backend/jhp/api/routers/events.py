"""GET /api/events: server-sent events tailing the worker's event bus (WP6)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import Engine

from jhp.pipeline.clock import SystemClock
from jhp.pipeline.api_deps import get_clock, get_engine
from jhp.pipeline.events import EventReader, stream_frames

router = APIRouter()


def _last_event_id(request: Request, reader: EventReader) -> int:
    raw = request.headers.get("last-event-id", "")
    if raw.isdigit() and len(raw) <= 12:
        return int(raw)
    return reader.latest_id()  # a fresh connection sees new events only, never a replay storm


@router.get("/api/events", tags=["events"], response_class=StreamingResponse)
async def events(request: Request, engine: Annotated[Engine, Depends(get_engine)], clock: Annotated[SystemClock, Depends(get_clock)]) -> StreamingResponse:
    reader = EventReader(engine)
    start = _last_event_id(request, reader)
    return StreamingResponse(
        stream_frames(reader, start, clock.now), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff"})
