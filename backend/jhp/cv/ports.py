"""Local ports of what WP5 needs from other packages and the contract does not provide (see report: contract requests)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from contracts.models import Job


@dataclass(frozen=True)
class JobContext:
    """What tailoring and drafts need to know about a job. Posting text is untrusted DATA."""

    job_id: str
    company: str
    role: str
    location: str | None
    posting_text: str


@runtime_checkable
class JobContextProvider(Protocol):
    def get(self, job_id: str) -> JobContext | None:
        """Read-only view over jobs + postings (WP1/WP3 tables); None when the job does not exist."""
        ...


@dataclass(frozen=True)
class ContactContext:
    contact_id: int
    job_id: str
    name: str | None
    title: str | None


@runtime_checkable
class ContactProvider(Protocol):
    def get(self, contact_id: int) -> ContactContext | None: ...


@runtime_checkable
class JobReader(Protocol):
    def get_job(self, job_id: str) -> Job | None:
        """The job as the API shows it (WP1 owns `jobs`); None when it does not exist."""
        ...
