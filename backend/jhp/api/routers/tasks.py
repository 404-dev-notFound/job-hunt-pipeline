"""GET /api/tasks/{id} (WP6): poll a queued task."""
from __future__ import annotations

from typing import Annotated

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import Engine, select

from contracts import tables
from contracts.models import Task
from jhp.pipeline.api_deps import get_engine
from jhp.pipeline.clock import from_iso

router = APIRouter()


@router.get("/api/tasks/{task_id}", response_model=Task, tags=["tasks"])
def read_task(task_id: int, engine: Annotated[Engine, Depends(get_engine)]) -> Task:
    with engine.connect() as conn:
        row = conn.execute(select(tables.tasks).where(tables.tasks.c.id == task_id)).first() if task_id > 0 else None
    if row is None:
        raise HTTPException(status_code=404, detail="task not found")
    try:
        return Task(id=row.id, kind=row.kind, payload=json.loads(row.payload or "{}"), status=row.status,
                    result=json.loads(row.result) if row.result else None, error_code=row.error_code,
                    created_at=from_iso(row.created_at), finished_at=from_iso(row.finished_at))
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=500, detail="task row is not readable") from exc
