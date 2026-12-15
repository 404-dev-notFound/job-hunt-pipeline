"""HTTP request/response models of contract A8 (contracts/api_stub.py wires them into openapi.json).

Domain models shared with the worker live in contracts.models; this module holds
the API-only shapes. Every model is frozen and forbids unknown fields.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, StringConstraints

from contracts.models import Contract, HttpsUrl, JobId, JobStatus

# --------------------------------------------------------------------------- contacts, status history, documents

EmailAddress = Annotated[str, StringConstraints(max_length=254, pattern=r"^[^@\s<>]{1,64}@[A-Za-z0-9.-]{1,189}\.[A-Za-z]{2,24}$")]
ContactSource = Literal["manual", "apollo"]


class ContactCreate(Contract):
    """Body of POST /api/jobs/{id}/contacts (and the payload of ports.ContactsRepo.add)."""

    name: str = Field(min_length=1, max_length=200)
    title: str | None = Field(None, max_length=200)
    email: EmailAddress | None = None
    linkedin_url: HttpsUrl | None = None


class Contact(Contract):
    id: int
    job_id: JobId
    name: str = Field(max_length=200)
    title: str | None = Field(None, max_length=200)
    email: EmailAddress | None = None
    email_status: Literal["verified", "guessed", "unavailable", "unknown"] | None = None
    linkedin_url: HttpsUrl | None = None
    source: ContactSource
    credit_used: int = Field(0, ge=0, le=2)
    email_subject: str | None = Field(None, max_length=200)
    email_body: str | None = Field(None, max_length=4000)
    contacted_at: datetime | None = None
    created_at: datetime


class StatusEvent(Contract):
    id: int
    job_id: JobId
    from_status: JobStatus | None
    to_status: JobStatus
    source: Literal["user", "system", "import"]
    note: str | None = Field(None, max_length=500)
    at: datetime


DocumentKind = Literal[
    "cv_upload", "base_cv_tex", "tailored_tex", "tailored_pdf", "answers_md", "outreach_md", "cover_md", "launch_html",
    "export_zip",
]


def _relative_path(value: str) -> str:
    parts = value.split("/")
    if value.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("must be a relative path without empty, '.' or '..' segments")
    return value


# Relative to JHP_DATA_DIR or JHP_WORKSPACE_DIR; no absolute paths, no '..', forward slashes only.
RelativePath = Annotated[
    str, StringConstraints(max_length=500, pattern=r"^[A-Za-z0-9_./-]+$"), AfterValidator(_relative_path)
]
Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class DocumentCreate(Contract):
    """Payload of ports.DocumentsRepo.add (WP5 implements; WP6 adds launch_html, WP1 adds export_zip)."""

    job_id: JobId | None
    kind: DocumentKind
    path: RelativePath
    sha256: Sha256Hex
    size: int = Field(ge=0)
    mime: str = Field(max_length=100)
    guard_report: dict[str, Any] | None = None


class DocumentInfo(Contract):
    """GET /api/jobs/{id}/documents item. The storage path is never exposed; download by id."""

    id: int
    job_id: JobId | None
    kind: DocumentKind
    file_name: str = Field(max_length=200)
    sha256: Sha256Hex
    size: int = Field(ge=0)
    mime: str = Field(max_length=100)
    created_at: datetime
