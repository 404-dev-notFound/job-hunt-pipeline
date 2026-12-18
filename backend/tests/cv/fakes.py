"""In-memory fakes for the ports WP5 consumes (LLM router, job context, profile, jobs repo, contacts, render)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from contracts.models import JobStatus, Profile, RenderLimits
from contracts.ports import LLMError, LLMRequest, LLMResult, RenderOutcome

from jhp.cv.ports import ContactContext, JobContext


class FakeLLM:
    """Returns canned `parsed` dicts per prompt name (a dict, or a callable(request) -> dict); records requests."""

    def __init__(self, replies: dict[str, Any]) -> None:
        self.replies = replies
        self.requests: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResult:
        self.requests.append(req)
        reply = self.replies[req.prompt_name]
        if isinstance(reply, LLMError):
            raise reply
        parsed = reply(req) if callable(reply) else reply
        return LLMResult(parsed=parsed, model="fake", tokens_in=1, tokens_out=1, est_cost_usd=0.0)


class FakeRender:
    """compile: returns a fake PDF (or the given outcome); extract: returns canned text."""

    def __init__(self, text: str = "", compile_outcome: Callable[[dict], RenderOutcome] | None = None) -> None:
        self.text = text
        self.compile_outcome = compile_outcome
        self.compiled: list[dict[str, bytes]] = []

    def compile(self, files: dict[str, bytes], limits: RenderLimits) -> RenderOutcome:
        self.compiled.append(files)
        if self.compile_outcome:
            return self.compile_outcome(files)
        return RenderOutcome(ok=True, error_code=None, files={"cv.pdf": b"%PDF-1.5 fake"}, pages=1)

    def extract(self, name: str, data: bytes) -> str:
        return self.text


class FakeJobs:
    jobs: dict = {}

    def get_job(self, job_id: str):
        return self.jobs.get(job_id)

    def __init__(self, contexts: dict[str, JobContext]) -> None:
        self.contexts = contexts
        self.prepared: list[tuple[str, str | None, str, datetime]] = []
        self.reviewed: list[tuple[str, datetime]] = []
        self.statuses: dict[str, JobStatus] = {}

    def get(self, job_id: str) -> JobContext | None:
        return self.contexts.get(job_id)

    def mark_prepared(self, job_id: str, cv_flag: str | None, folder: str, prepared_at: datetime) -> None:
        self.prepared.append((job_id, cv_flag, folder, prepared_at))

    def mark_reviewed(self, job_id: str, reviewed_at: datetime) -> None:
        self.reviewed.append((job_id, reviewed_at))


class FakeProfile:
    def __init__(self, **fields: Any) -> None:
        self.profile = Profile(**fields)
        self.base_doc: int | None = fields.get("base_cv_document_id")

    def get(self) -> Profile:
        return self.profile.model_copy(update={"base_cv_document_id": self.base_doc})

    def set_base_cv_document(self, document_id: int) -> None:
        self.base_doc = document_id


class FakeContacts:
    def __init__(self, contacts: dict[int, ContactContext]) -> None:
        self.contacts = contacts
        self.drafts: dict[int, tuple[str, str]] = {}

    def get(self, contact_id: int) -> ContactContext | None:
        return self.contacts.get(contact_id)

    def set_draft(self, contact_id: int, email_subject: str, email_body: str) -> None:
        self.drafts[contact_id] = (email_subject, email_body)
