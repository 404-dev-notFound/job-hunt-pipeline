"""GET/PUT /api/schedule (WP6)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from contracts.api_models import Schedule, ScheduleUpdate
from jhp.pipeline.clock import SystemClock
from jhp.pipeline.api_deps import get_clock, get_store
from jhp.pipeline.store import RunStore

router = APIRouter()


@router.get("/api/schedule", response_model=Schedule, tags=["schedule"])
def read_schedule(store: Annotated[RunStore, Depends(get_store)]) -> Schedule:
    return store.get_schedule()


@router.put("/api/schedule", response_model=Schedule, tags=["schedule"])
def replace_schedule(body: ScheduleUpdate, store: Annotated[RunStore, Depends(get_store)], clock: Annotated[SystemClock, Depends(get_clock)]) -> Schedule:
    try:
        return store.save_schedule(body, clock.now())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
