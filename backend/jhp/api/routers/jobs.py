"""Jobs: list, detail, user edits, status history, and the contacts of a job."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from contracts.api_models import (
    MAX_PAGE_LIMIT, Contact, ContactCreate, FollowUp, FollowUpAction, FollowUpSchedule, JobActivity, JobsPage, StatusEvent,
)
from contracts.models import Job, JobPatch, JobStatus
from jhp.api.deps import IntIdParam, JobIdParam, ServicesDep
from jhp.db.followups import FollowUps
from jhp.integrations.store import IntegrationsStore
from jhp.onboarding.privacy import PRIVACY_VERSION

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
    services.events.append("contact.added", "job", id)
    return contact


@router.delete("/api/contacts/{id}", status_code=204)
def delete_contact(id: IntIdParam, services: ServicesDep) -> Response:
    contact = services.contacts.get(id)
    services.contacts.delete(id)
    if contact:
        services.events.append("contact.deleted", "job", contact.job_id)
    return Response(status_code=204)


@router.get("/api/jobs/{id}/activity", response_model=list[JobActivity])
def job_activity(id: JobIdParam, services: ServicesDep) -> list[JobActivity]:
    read_job(id, services)
    return FollowUps(services.engine).activities(id)


@router.get("/api/jobs/{id}/follow-up", response_model=FollowUp | None)
def read_followup(id: JobIdParam, services: ServicesDep) -> FollowUp | None:
    read_job(id, services)
    return FollowUps(services.engine).get(id)


@router.put("/api/jobs/{id}/follow-up", response_model=FollowUp)
def schedule_followup(id: JobIdParam, body: FollowUpSchedule, services: ServicesDep) -> FollowUp:
    if services.settings.get().privacy_ack_version != PRIVACY_VERSION:
        raise HTTPException(409, "Acknowledge the privacy notice before scheduling AI drafts.")
    if body.channel == "gmail":
        gmail = IntegrationsStore(services.engine).get("gmail")
        if not (gmail and gmail.status == "ok" and gmail.config.get("enabled") and gmail.config.get("send_followups")
                and services.secrets.get("gmail:followup_refresh_token")):
            raise HTTPException(409, "Enable Gmail follow-up sending and reconnect Gmail in setup first.")
    return FollowUps(services.engine).schedule(id, body)


@router.patch("/api/jobs/{id}/follow-up", response_model=FollowUp)
def act_on_followup(id: JobIdParam, body: FollowUpAction, services: ServicesDep) -> FollowUp:
    return FollowUps(services.engine).act(id, body.action)
