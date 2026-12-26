"""Privacy screen backends: network log, export-everything and delete-everything (both run as worker tasks)."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from contracts.api_models import NetworkLogEntry
from contracts.models import DeleteEverything, TaskKind, TaskRef
from jhp.api.deps import ServicesDep
from jhp.export.runs import active_run_count

router = APIRouter()


@router.get("/api/network-log", response_model=list[NetworkLogEntry])
def network_log(
    services: ServicesDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    before: Annotated[datetime | None, Query()] = None,
    outside_runs: Annotated[bool, Query()] = False,
) -> list[NetworkLogEntry]:
    return services.network_log.list(limit=limit, before=before, outside_runs=outside_runs)


@router.post("/api/export", response_model=TaskRef, status_code=202)
def export_everything(services: ServicesDep) -> TaskRef:
    return TaskRef(task_id=services.tasks.enqueue_unique(TaskKind.EXPORT))


@router.post("/api/delete-everything", response_model=TaskRef, status_code=202)
def delete_everything(body: DeleteEverything, services: ServicesDep) -> TaskRef:
    if active_run_count(services.engine):
        raise HTTPException(status_code=409, detail="A pipeline run is active. Wait for it to finish or stop it, "
                                                    "then delete everything again.")
    return TaskRef(task_id=services.tasks.enqueue_unique(TaskKind.DELETE_EVERYTHING))
