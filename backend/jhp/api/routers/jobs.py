"""Jobs: list, detail, user edits, status history, and the contacts of a job."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from contracts.api_models import MAX_PAGE_LIMIT, Contact, ContactCreate, JobsPage, StatusEvent
from contracts.models import Job, JobPatch, JobStatus
from jhp.api.deps import IntIdParam, JobIdParam, ServicesDep

router = APIRouter()


@router.get("/api/jobs", response_model=JobsPage)
def list_jobs(
    services: ServicesDep,
    status: Annotated[JobStatus | None, Query()] = None,
    min_score: Annotated[float | None, Query(ge=0, le=5)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    source: Annotated[str | None, Query(max_length=80)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> JobsPage:
    return services.jobs.list_jobs(status=status, min_score=min_score, q=q, source=source, page=page, limit=limit)


@router.get("/api/jobs/{id}", response_model=Job)
def read_job(id: JobIdParam, services: ServicesDep) -> Job:
    job = services.jobs.get(id)
    if job is None:
        raise HTTPException(status_code=404, detail="not found")
    return job


@router.patch("/api/jobs/{id}", response_model=Job)
def patch_job(id: JobIdParam, body: JobPatch, services: ServicesDep) -> Job:
    job = services.jobs.patch(id, body)
    services.events.append("job.patch", "job", id, {"fields": sorted(body.model_fields_set)})
    return job


@router.get("/api/jobs/{id}/events", response_model=list[StatusEvent])
def job_events(id: JobIdParam, services: ServicesDep) -> list[StatusEvent]:
    return services.jobs.events(id)


@router.post("/api/jobs/{id}/contacts", response_model=Contact, status_code=201)
def add_contact(id: JobIdParam, body: ContactCreate, services: ServicesDep) -> Contact:
    contact_id = services.contacts.add(id, body, "manual")
    contact = services.contacts.get(contact_id)
    assert contact is not None
    return contact


@router.delete("/api/contacts/{id}", status_code=204)
def delete_contact(id: IntIdParam, services: ServicesDep) -> Response:
    services.contacts.delete(id)
    return Response(status_code=204)
