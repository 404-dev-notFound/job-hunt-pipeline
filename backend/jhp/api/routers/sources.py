"""Sources (WP2): list, bulk enable/disable, add a custom source, add one from a careers URL, health.

The api never fetches anything: `add-url` queues a `detect_source` task and the worker (the one process with a route to
the scanner) answers it; saving the detected source is the user's second step (POST /api/sources/custom).
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException

from contracts.api_models import AddSourceUrl, JobBoard, Source, SourceCustom, SourceHealth, SourcePatch, SourcePatchResult
from contracts.models import TaskKind, TaskRef
from jhp.api.deps import ServicesDep
from jhp.sources.entry_check import entry_problem
from jhp.sources.job_boards import JOB_BOARDS
from jhp.sources.store import SourcesStore, TooManySources

router = APIRouter(tags=["sources"])
MAX_ENTRY_CHARS = 2000
MAX_SOURCE_ID = 2**63 - 1  # SQLite INTEGER


@router.get("/api/sources/job-boards", response_model=list[JobBoard])
def list_job_boards(_services: ServicesDep) -> tuple[JobBoard, ...]:
    return JOB_BOARDS


@router.get("/api/sources", response_model=list[Source])
def list_sources(services: ServicesDep) -> list[Source]:
    return SourcesStore(services.engine).list()


@router.patch("/api/sources", response_model=SourcePatchResult)
def patch_sources(body: SourcePatch, services: ServicesDep) -> SourcePatchResult:
    if any(not 1 <= source_id <= MAX_SOURCE_ID for source_id in body.source_ids):
        raise HTTPException(status_code=422, detail="source_ids must be ids of existing sources")
    updated = SourcesStore(services.engine).set_enabled(body.source_ids, body.enabled)
    services.events.append("sources.patch", "source", None, {"count": updated, "enabled": body.enabled})
    return SourcePatchResult(updated=updated)


@router.post("/api/sources/custom", response_model=Source, status_code=201)
def add_custom_source(body: SourceCustom, services: ServicesDep) -> Source:
    problem = entry_problem(body.entry)  # first: it also refuses nesting that json.dumps cannot handle
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if len(json.dumps(body.entry)) > MAX_ENTRY_CHARS:
        raise HTTPException(status_code=422, detail="entry is too large")
    try:
        created = SourcesStore(services.engine).add_custom(body)
    except TooManySources as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    services.events.append("sources.custom", "source", str(created.id), {"provider": created.provider})
    return created


@router.post("/api/sources/add-url", response_model=TaskRef, status_code=202)
def add_source_from_url(body: AddSourceUrl, services: ServicesDep) -> TaskRef:
    return TaskRef(task_id=services.tasks.enqueue(TaskKind.DETECT_SOURCE, body.model_dump(mode="json", exclude_none=True)))


@router.get("/api/sources/health", response_model=list[SourceHealth])
def sources_health(services: ServicesDep) -> list[SourceHealth]:
    return SourcesStore(services.engine).health()
