"""POST /api/runs (run now or dry run), GET /api/runs, GET /api/runs/{id} (WP6).

The api only queues a row: the worker container executes it. At most one run is queued or running (409).
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from contracts.models import Run, RunCreate
from jhp.pipeline.clock import SystemClock
from jhp.pipeline.api_deps import get_clock, get_store
from jhp.pipeline.store import RunActive, RunStore

router = APIRouter()
MAX_LIMIT = 100


@router.post("/api/runs", response_model=Run, status_code=202, tags=["runs"])
def start_run(body: RunCreate, store: Annotated[RunStore, Depends(get_store)], clock: Annotated[SystemClock, Depends(get_clock)]) -> Run:
    try:
        run_id = store.create_run("manual", body.dry_run, clock.now())
    except RunActive as exc:
        raise HTTPException(status_code=409, detail="a run is already queued or running") from exc
    run = store.get_run(run_id) if run_id is not None else None
    if run is None:
        raise HTTPException(status_code=500, detail="run was not created")
    return run


@router.get("/api/runs", response_model=list[Run], tags=["runs"])
def list_runs(store: Annotated[RunStore, Depends(get_store)],
              limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 20,
              offset: Annotated[int, Query(ge=0, le=100_000)] = 0) -> list[Run]:
    return store.list_runs(limit, offset)


@router.get("/api/runs/{run_id}", response_model=Run, tags=["runs"])
def read_run(run_id: int, store: Annotated[RunStore, Depends(get_store)]) -> Run:
    run = store.get_run(run_id) if run_id > 0 else None
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return run
