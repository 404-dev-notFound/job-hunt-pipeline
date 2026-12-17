"""FastAPI dependencies for WP6's routers (no outbound code: this module is reachable from jhp.api)."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine

from jhp.pipeline.clock import SystemClock
from jhp.pipeline.store import RunStore


def get_engine(request: Request) -> Engine:
    """The app-wide engine. WP1's app factory sets `app.state.engine`; until then one is built from JHP_DATA_DIR."""
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        from jhp.db.engine import database_path
        from jhp.pipeline.engine import make_engine

        engine = make_engine(database_path())
        request.app.state.engine = engine
    return engine


def get_clock() -> SystemClock:
    return SystemClock()


def get_store(engine: Annotated[Engine, Depends(get_engine)]) -> RunStore:
    return RunStore(engine)
