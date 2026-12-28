"""Drafts service (ports.Drafts): answers, outreach and an optional cover letter.

Each draft: LLM (template of the prompt library, output model from the contract) -> cited facts must be confirmed -> every
statement passes the fact gate against the union grounding -> what is blocked gets ONE more try with the rules it broke ->
markdown file in the job's folder + a `documents` row (and the contact's email draft for outreach). An answer that is still
blocked is left out and listed as not drafted; the step fails only when nothing passes. Nothing is ever sent: drafts are files
for the user to review.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from contracts.api_models import DocumentCreate
from contracts.llm_outputs import AnswersDraft, CoverDraft, OutreachDraft
from contracts.models import FactCard, GuardCheck, GuardReport
from contracts.ports import ContactsRepo, LLMError, LLMRouter, ProfileRepo
from pydantic import BaseModel, ValidationError

from jhp.cv import prompts
from jhp.cv.documents import BlobStore, DocumentStore, StorageError
from jhp.cv.fact_gate import GateConfig, Grounding, blocked, check_text
from jhp.cv.facts import FactStore
from jhp.cv.ports import ContactContext, ContactProvider, JobContext, JobContextProvider
from jhp.cv.workspace import application_folder
from jhp.drafts.document import JudgedAnswer, answers_markdown, plain
from jhp.drafts.findings import as_data, repair_rules
from jhp.drafts.grounding import union_grounding
from jhp.drafts.sheet import fact_sheet
from jhp.llm.errors import stored_code
from jhp.llm.prompts import PromptLibrary

FATAL_LLM = frozenset({"budget_stopped", "invalid_key", "no_credit"})
MAX_ANSWERS = 4  # stated in answers.j2
REPAIR_POSTING_CHARS = 4000  # the second try needs the job, not all of its text
log = logging.getLogger("jhp.drafts")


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


@dataclass(frozen=True)
class _Job:
    """What every draft of one job is written from and checked against."""

    ctx: JobContext
    grounding: Grounding
    facts: dict[int, FactCard]
    sheet: str
    contact: ContactContext | None = None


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
    library: PromptLibrary = field(default_factory=PromptLibrary)

    # -- public (ports.Drafts) -------------------------------------------------------------------

    async def answers(self, job_id: str) -> Path:
        job = self._prepare(job_id)
        draft, written_by = await self._ask("answers", AnswersDraft, job)
        judged = [self._judge(a.question, a.answer, a.fact_ids, job, n) for n, a in enumerate(draft.answers[:MAX_ANSWERS])]
        blocked_ones = [a for a in judged if not a.passed]
        if blocked_ones:
            judged, repaired_by = await self._repair_answers(judged, blocked_ones, job)
            written_by = [*written_by, *repaired_by]
        if not any(a.passed for a in judged):
            raise DraftError("all_rejected", "no answer passed the fact check")
        body = answers_markdown(job.ctx.role, job.ctx.company, judged, job.facts)
        return self._write(job.ctx, "answers.md", "answers_md", body, [*written_by, *(c for a in judged for c in a.checks)])

    async def outreach(self, job_id: str, contact_id: int) -> Path:
        job = self._outreach_job(job_id, contact_id)
        subject, body, checks = await self._outreach_text("outreach", job)
        self.contacts.set_draft(contact_id, subject, body)
        return self._write(job.ctx, f"outreach-{contact_id}.md", "outreach_md", f"Subject: {subject}\n\n{body}\n", checks)

    async def follow_up(self, job_id: str, contact_id: int) -> str:
        _, body, _ = await self._outreach_text("follow_up", self._outreach_job(job_id, contact_id))
        return body

    def _outreach_job(self, job_id: str, contact_id: int) -> _Job:
        contact = self.contact_lookup.get(contact_id)
        if contact is None or contact.job_id != job_id:
            raise DraftError("unknown_contact", "the contact does not belong to this job")
        return self._prepare(job_id, contact)

    async def _outreach_text(self, name: str, job: _Job) -> tuple[str, str, list[GuardCheck]]:
        def check(draft: OutreachDraft) -> list[GuardCheck]:
            return self._check(draft.subject, draft.fact_ids, job, "subject") + self._check(draft.body, draft.fact_ids, job, "body")

        draft, checks = await self._letter(name, OutreachDraft, job, check, lambda d: f"{d.subject}\n{d.body}",
                                           "the outreach draft failed the fact check")
        body = "\n".join(plain(line) for line in draft.body.splitlines() if line.strip())
        if not body.strip():
            raise DraftError("bad_output", "the model returned an empty draft")
        return plain(draft.subject), body, checks

    async def cover(self, job_id: str) -> Path:
        if not self.profile.get().cover_letters_enabled:
            raise DraftError("disabled", "cover letters are switched off in the profile")
        job = self._prepare(job_id)

        def check(draft: CoverDraft) -> list[GuardCheck]:
            return [c for p in draft.paragraphs for c in self._check(p, draft.fact_ids, job, "cover")]

        draft, checks = await self._letter("cover", CoverDraft, job, check, lambda d: "\n".join(d.paragraphs),
                                           "the cover letter failed the fact check")
        return self._write(job.ctx, "cover.md", "cover_md", "\n\n".join(plain(p) for p in draft.paragraphs) + "\n", checks)

    # -- one more try ----------------------------------------------------------------------------

    async def _repair_answers(self, judged: list[JudgedAnswer], bad: list[JudgedAnswer], job: _Job) -> tuple[list[JudgedAnswer], list[GuardCheck]]:
        """One request for all blocked answers: one more try for each. When it fails, the answers that passed are kept."""
        findings = [c for a in bad for c in a.checks]
        rejected = "\n\n".join(f"Rejected answer {n}\nQuestion: {a.question}\nAnswer: {a.answer}\n{as_data(a.checks)}" for n, a in enumerate(bad, start=1))
        rules = f"{repair_rules(findings)}\n- Return exactly {len(bad)} answers, in the order of the rejected ones, with their questions."
        try:
            draft, repaired_by = await self._ask("answers", AnswersDraft, job, rules, rejected)
        except (LLMError, DraftError) as err:
            log.warning("drafts: second try of the answers failed code=%s", err.code)
            if isinstance(err, LLMError) and not any(a.passed for a in judged):
                raise
            return judged, []
        if len(draft.answers) != len(bad):  # which answer belongs to which question is unknown
            log.warning("drafts: second try returned %d answers for %d", len(draft.answers), len(bad))
            return judged, []
        second = iter(draft.answers)
        result = []
        for number, item in enumerate(judged):
            if item.passed:
                result.append(item)
                continue
            again = next(second)
            question = item.question if item.question_ok else again.question
            result.append(self._judge(question, again.answer, again.fact_ids, job, number))
        return result, repaired_by

    async def _letter[T: BaseModel](self, name: str, model: type[T], job: _Job, check: Callable[[T], list[GuardCheck]],
                                    text_of: Callable[[T], str], failure: str) -> tuple[T, list[GuardCheck]]:
        """A draft that stands or falls as a whole: written, checked, and written once more when the check blocks it."""
        draft, written_by = await self._ask(name, model, job)
        found = check(draft)
        if blocked(found):
            draft, written_by = await self._ask(name, model, job, repair_rules(found), f"Rejected text\n{text_of(draft)}\n{as_data(found)}")
            found = check(draft)
        if blocked(found):
            raise DraftError("all_rejected", failure)
        return draft, [*written_by, *found]

    # -- internals -------------------------------------------------------------------------------

    def _prepare(self, job_id: str, contact: ContactContext | None = None) -> _Job:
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
        grounding = union_grounding(confirmed, base_tex, profile, company=ctx.company, role=ctx.role, posting_text=ctx.posting_text,
                                    extra_entities=f"{contact.name or ''} {contact.title or ''}" if contact else "")
        return _Job(ctx, grounding, {c.id: c for c in confirmed if c.id is not None}, fact_sheet(confirmed), contact)

    async def _ask[T: BaseModel](self, name: str, model: type[T], job: _Job, rules: str = "", rejected: str = "") -> tuple[T, list[GuardCheck]]:
        """`rules` are our own fixed sentences (trusted). `rejected` holds the model's words: untrusted, next to the posting."""
        ctx, contact = job.ctx, job.contact
        posting = ctx.posting_text[:REPAIR_POSTING_CHARS] if rejected else ctx.posting_text
        untrusted = prompts.untrusted_bundle(posting, company=ctx.company, role=ctx.role,
                                             contact_name=contact.name if contact else None, contact_title=contact.title if contact else None)
        if rejected:
            untrusted = prompts.clip(f"{untrusted}\n\n{rejected}")
        context = {"facts_block": job.sheet, **({"repair_rules": rules} if rules else {})}
        try:
            result = await self.llm.complete(self.library.build_request(name, untrusted_text=untrusted, context=context))
        except LLMError as err:
            if err.code in FATAL_LLM:
                raise
            raise DraftError("llm_failed", stored_code(err)) from err
        try:
            return model.model_validate(result.parsed), [GuardCheck(code="model_used", severity="info", message=f"written by {result.model}")]
        except ValidationError as exc:
            raise DraftError("bad_output", "the model returned an invalid draft") from exc

    def _judge(self, question: str, answer: str, fact_ids: Sequence[int], job: _Job, number: int) -> JudgedAnswer:
        about_question = unsafe_text_checks(question, job.grounding.allowed_text, f"question-{number}")
        checks = [*about_question, *self._check(answer, fact_ids, job, f"answer-{number}")]
        return JudgedAnswer(question, answer, tuple(fact_ids), tuple(checks), question_ok=not about_question)

    def _check(self, text: str, fact_ids: Sequence[int], job: _Job, slot: str) -> list[GuardCheck]:
        found = [GuardCheck(code="unconfirmed_fact", severity="block", message=f"fact {f} is not a confirmed fact", slot_id=slot)
                 for f in fact_ids if f not in job.facts]
        if not fact_ids:
            found = [GuardCheck(code="no_fact_cited", severity="block", message="the text cites no confirmed fact", slot_id=slot)]
        return found + check_text(text, job.grounding, self.gate, slot_id=slot) + unsafe_text_checks(text, job.grounding.allowed_text, slot)

    def _write(self, ctx: JobContext, name: str, kind: str, content: str, checks: list[GuardCheck]) -> Path:
        folder = application_folder(ctx.job_id, ctx.company, ctx.role)
        rel = f"{folder}/{name}"
        sha, size = self.blobs.write(rel, content.encode("utf-8"))
        # only text that passed is ever written: a blocking check in the list belongs to an answer that was left out
        report = GuardReport(ok=True, checks=checks[:200])
        self.docs.add(DocumentCreate(job_id=ctx.job_id, kind=kind, path=rel, sha256=sha, size=size, mime="text/markdown", guard_report=report))
        return self.blobs.path_of(rel)
