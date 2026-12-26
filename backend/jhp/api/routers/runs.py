"""POST /api/runs (run now or dry run), GET /api/runs, GET /api/runs/{id} and its /network (WP6).

The api only queues a row: the worker container executes it. At most one run is queued or running (409).
POST answers with the queued run, so the UI can open its page at once.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from contracts.api_models import RunDetail, RunNetworkHost, RunSummary
from contracts.models import Run, RunCreate
from jhp.pipeline.activity import RunActivity
from jhp.pipeline.clock import SystemClock
from jhp.pipeline.api_deps import get_activity, get_clock, get_store
from jhp.pipeline.store import RunActive, RunStore

router = APIRouter()
MAX_LIMIT = 100
MAX_ID = 2**63 - 1  # what SQLite can hold; a larger number is simply not a run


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


@router.get("/api/runs", response_model=list[RunSummary], tags=["runs"])
def list_runs(activity: Annotated[RunActivity, Depends(get_activity)], clock: Annotated[SystemClock, Depends(get_clock)],
              limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 20,
              offset: Annotated[int, Query(ge=0, le=100_000)] = 0) -> list[RunSummary]:
    return activity.list(limit, offset, clock.now())


@router.get("/api/runs/{run_id}", response_model=RunDetail, tags=["runs"])
def read_run(run_id: int, activity: Annotated[RunActivity, Depends(get_activity)],
             clock: Annotated[SystemClock, Depends(get_clock)]) -> RunDetail:
    detail = activity.detail(run_id, clock.now()) if 0 < run_id <= MAX_ID else None
    if detail is None:
        raise HTTPException(status_code=404, detail="run not found")
    return detail


@router.get("/api/runs/{run_id}/network", response_model=list[RunNetworkHost], tags=["runs"])
def read_run_network(run_id: int, activity: Annotated[RunActivity, Depends(get_activity)],
                     clock: Annotated[SystemClock, Depends(get_clock)]) -> list[RunNetworkHost]:
    hosts = activity.network(run_id, clock.now()) if 0 < run_id <= MAX_ID else None
    if hosts is None:
        raise HTTPException(status_code=404, detail="run not found")
    return hosts
