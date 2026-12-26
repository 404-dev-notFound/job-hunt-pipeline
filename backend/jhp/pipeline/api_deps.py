"""FastAPI dependencies for WP6's routers (no outbound code: this module is reachable from jhp.api)."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import Engine

from jhp.pipeline.activity import RunActivity
from jhp.pipeline.clock import SystemClock
from jhp.pipeline.store import RunStore


def get_engine(request: Request) -> Engine:
    """The app-wide engine: the api lifespan sets `app.state.engine` (jhp/api/wiring.py). No engine means not started."""
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="service is starting")
    return engine


def get_clock() -> SystemClock:
    return SystemClock()


def get_store(engine: Annotated[Engine, Depends(get_engine)]) -> RunStore:
    return RunStore(engine)


def get_activity(engine: Annotated[Engine, Depends(get_engine)]) -> RunActivity:
    return RunActivity(engine)
