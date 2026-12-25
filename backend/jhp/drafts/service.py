"""Drafts service (ports.Drafts): answers, outreach and an optional cover letter.

Each draft: LLM (output model from the contract) -> cited facts must be confirmed -> every statement passes the fact
gate against the union grounding -> markdown file in the job's folder + a `documents` row (and the contact's email
draft for outreach). Nothing is ever sent: drafts are files for the user to review.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from contracts.api_models import DocumentCreate
from contracts.llm_outputs import AnswersDraft, CoverDraft, OutreachDraft
from contracts.models import GuardCheck, GuardReport
from contracts.ports import ContactsRepo, LLMError, LLMRouter, ProfileRepo
from pydantic import BaseModel, ValidationError

from jhp.cv import prompts
from jhp.cv.documents import BlobStore, DocumentStore, StorageError
from jhp.cv.fact_gate import GateConfig, Grounding, blocked, check_text
from jhp.cv.facts import FactStore, prompt_block
from jhp.cv.ports import ContactContext, ContactProvider, JobContext, JobContextProvider
from jhp.cv.workspace import application_folder
from jhp.drafts.grounding import union_grounding
from jhp.llm.errors import stored_code
from jhp.llm.prompts import SPECS

FATAL_LLM = frozenset({"budget_stopped", "invalid_key", "no_credit"})
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class DraftError(Exception):
    """A draft could not be produced; `code` is machine-readable (no_facts, llm_failed, bad_output, all_rejected, disabled...)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


_MARKUP = re.compile(r"[<>]|\]\(|\{\{|\}\}|\[[^\]\n]{1,40}\]")
_SCHEME = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{1,15}):(?=\S)")
_INJECTION = re.compile(r"ignore\s+(?:all\s+|the\s+|any\s+)?(?:previous|prior|above)\s+(?:instructions|rules)|system\s+prompt|you\s+are\s+now", re.I)


def unsafe_text_checks(text: str, allowed_text: str, slot_id: str | None) -> list[GuardCheck]:
    """Findings for text that would be written to a .md file or an email draft: markup, links, placeholders, injection."""

    def block(code: str, message: str) -> GuardCheck:
        return GuardCheck(code=code, severity="block", message=message, slot_id=slot_id)

    found: list[GuardCheck] = []
    if _MARKUP.search(text):
        found.append(block("markup_in_draft", "drafts are plain text: no HTML, markdown links, brackets or placeholders"))
    for match in _SCHEME.finditer(text):
        scheme = match.group(1).lower()
        url = re.match(r"\S+", text[match.start():])
        if scheme != "https" or url is None or url.group(0).rstrip(".,;)") not in allowed_text:
            found.append(block("link_in_draft", "links are not allowed unless the exact https URL is in your own facts"))
            break
    if _INJECTION.search(text):
        found.append(block("injection_text", "the draft contains instruction-like text"))
    return found


def plain(text: str) -> str:
    """Single-line plain text for markdown output: no control characters, no markup-significant line starts."""
    return " ".join(_CONTROL.sub(" ", text).split())


@dataclass
class DraftService:
    llm: LLMRouter
    facts: FactStore
    docs: DocumentStore
    blobs: BlobStore
    contexts: JobContextProvider
    profile: ProfileRepo
    contacts: ContactsRepo
    contact_lookup: ContactProvider
    now: Callable[[], datetime]
    gate: GateConfig = field(default_factory=GateConfig)

    # -- public (ports.Drafts) -------------------------------------------------------------------

    async def answers(self, job_id: str) -> Path:
        ctx, grounding, block, ids = self._prepare(job_id)
        draft, written_by = await self._ask("answers", prompts.ANSWERS_SYSTEM, AnswersDraft, block, ctx)
        accepted, checks = [], []
        for item in draft.answers:
            found = unsafe_text_checks(item.question, grounding.allowed_text, f"question-{len(accepted)}") + self._check(item.answer, item.fact_ids, grounding, ids, f"answer-{len(accepted)}")
            checks.extend(found)
            if not blocked(found):
                accepted.append(item)
        if not accepted:
            raise DraftError("all_rejected", "no answer passed the fact check")
        body = f"# Answers for {plain(ctx.role)} at {plain(ctx.company)}\n\n" + "\n\n".join(
            f"## {plain(a.question)}\n\n{plain(a.answer)}" for a in accepted) + "\n"
        return self._write(ctx, "answers.md", "answers_md", body, [written_by, *checks])

    async def outreach(self, job_id: str, contact_id: int) -> Path:
        contact = self.contact_lookup.get(contact_id)
        if contact is None or contact.job_id != job_id:
            raise DraftError("unknown_contact", "the contact does not belong to this job")
        ctx, grounding, block, ids = self._prepare(job_id, extra_entities=f"{contact.name or ''} {contact.title or ''}")
        draft, written_by = await self._ask("outreach", prompts.OUTREACH_SYSTEM, OutreachDraft, block, ctx, contact)
        found = self._check(draft.subject, draft.fact_ids, grounding, ids, "subject") + self._check(draft.body, draft.fact_ids, grounding, ids, "body")
        if blocked(found):
            raise DraftError("all_rejected", "the outreach draft failed the fact check")
        subject, body = plain(draft.subject), "\n".join(plain(line) for line in draft.body.splitlines() if line.strip())
        self.contacts.set_draft(contact_id, subject, body)
        return self._write(ctx, f"outreach-{contact_id}.md", "outreach_md", f"Subject: {subject}\n\n{body}\n", [written_by, *found])

    async def cover(self, job_id: str) -> Path:
        if not self.profile.get().cover_letters_enabled:
            raise DraftError("disabled", "cover letters are switched off in the profile")
        ctx, grounding, block, ids = self._prepare(job_id)
        draft, written_by = await self._ask("cover", prompts.COVER_SYSTEM, CoverDraft, block, ctx)
        found = [c for p in draft.paragraphs for c in self._check(p, draft.fact_ids, grounding, ids, "cover")]
        if blocked(found):
            raise DraftError("all_rejected", "the cover letter failed the fact check")
        return self._write(ctx, "cover.md", "cover_md", "\n\n".join(plain(p) for p in draft.paragraphs) + "\n", [written_by, *found])

    # -- internals -------------------------------------------------------------------------------

    def _prepare(self, job_id: str, extra_entities: str = "") -> tuple[JobContext, Grounding, str, set[int | None]]:
        ctx = self.contexts.get(job_id)
        if ctx is None:
            raise DraftError("unknown_job", f"unknown job {job_id}")
        confirmed = self.facts.confirmed()
        if not confirmed:
            raise DraftError("no_facts", "confirm your facts first: drafts only use confirmed facts")
        profile = self.profile.get()
        base_tex = None
        if profile.base_cv_document_id is not None and (row := self.docs.get(profile.base_cv_document_id)) and row.kind == "base_cv_tex":
            try:
                base_tex = self.blobs.read(row.path).decode("utf-8")
            except (StorageError, UnicodeDecodeError):
                base_tex = None
        grounding = union_grounding(confirmed, base_tex, profile, company=ctx.company, role=ctx.role,
                                    posting_text=ctx.posting_text, extra_entities=extra_entities)
        return ctx, grounding, prompt_block(confirmed), {c.id for c in confirmed}

    async def _ask(self, name: str, system: str, model: type[BaseModel], block: str, ctx: JobContext, contact: ContactContext | None = None):
        untrusted = prompts.untrusted_bundle(ctx.posting_text, company=ctx.company, role=ctx.role,
                                             contact_name=contact.name if contact else None, contact_title=contact.title if contact else None)
        try:
            result = await self.llm.complete(prompts.request(name, system, [block], untrusted, SPECS[name].tier, 3000))
        except LLMError as err:
            if err.code in FATAL_LLM:
                raise
            raise DraftError("llm_failed", stored_code(err)) from err
        try:
            used = GuardCheck(code="model_used", severity="info", message=f"written by {result.model}")
            return model.model_validate(result.parsed), used
        except ValidationError as exc:
            raise DraftError("bad_output", "the model returned an invalid draft") from exc

    def _check(self, text: str, fact_ids: list[int], grounding: Grounding, ids: set, slot: str) -> list[GuardCheck]:
        found = [GuardCheck(code="unconfirmed_fact", severity="block", message=f"fact {f} is not a confirmed fact", slot_id=slot)
                 for f in fact_ids if f not in ids]
        return found + check_text(text, grounding, self.gate, slot_id=slot) + unsafe_text_checks(text, grounding.allowed_text, slot)

    def _write(self, ctx: JobContext, name: str, kind: str, content: str, checks: list[GuardCheck]) -> Path:
        folder = application_folder(ctx.job_id, ctx.company, ctx.role)
        rel = f"{folder}/{name}"
        sha, size = self.blobs.write(rel, content.encode("utf-8"))
        report = GuardReport(ok=not blocked(checks), checks=checks[:200])
        self.docs.add(DocumentCreate(job_id=ctx.job_id, kind=kind, path=rel, sha256=sha, size=size, mime="text/markdown", guard_report=report))
        return self.blobs.path_of(rel)
