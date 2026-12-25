"""Tailor the user's own CV for one job (ports.CvBuilder): LLM payload -> fact gate -> deterministic render -> guard
-> compile via the render sidecar -> page cap and ATS check -> documents. Any failure falls back to the base CV.

The model returns fact ids and plain wording only; this module never lets model text reach LaTeX except through
slots.apply_edits (escaped substitution into the user's file).
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from contracts.api_models import DocumentCreate
from contracts.models import GuardCheck, GuardReport, RenderLimits, TailoredCV
from contracts.ports import BuildResult, JobsRepo, LLMError, LLMRouter, ProfileRepo, RenderClient
from pydantic import ValidationError

from jhp.cv import prompts
from jhp.cv.ats_check import ats_check
from jhp.cv.cv_guard import check_tex
from jhp.cv.documents import BlobStore, DocumentRow, DocumentStore, StorageError
from jhp.cv.fact_gate import GateConfig, blocked, gate_payload
from jhp.cv.facts import FactStore, prompt_block
from jhp.cv.latex_policy import scan_tex
from jhp.cv.ports import JobContextProvider
from jhp.cv.slots import EditError, SlotMap, apply_edits, parse_slots, payload_to_edits
from jhp.cv.workspace import application_folder
from jhp.llm.errors import stored_code

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
FATAL_LLM = frozenset({"budget_stopped", "invalid_key", "no_credit"})
MAX_CHECKS = 200


def _check(code: str, severity: str, message: str, slot_id: str | None = None) -> GuardCheck:
    return GuardCheck(code=code, severity=severity, message=message[:300], slot_id=slot_id)


@dataclass(frozen=True)
class Compiled:
    """A compile result as the render sidecar reports it: the PDF, its text layer (read in the sandbox) and page count."""

    pdf: bytes
    text: str
    pages: int


@dataclass
class _Attempt:
    tex: str | None = None
    checks: list[GuardCheck] = field(default_factory=list)
    fallbacks: int = 0
    pdf: bytes | None = None
    pages: int | None = None


@dataclass
class CvPipeline:
    llm: LLMRouter
    render: RenderClient
    facts: FactStore
    docs: DocumentStore
    blobs: BlobStore
    jobs: JobsRepo
    contexts: JobContextProvider
    profile: ProfileRepo
    now: Callable[[], datetime]
    gate: GateConfig = field(default_factory=GateConfig)

    async def build(self, job_id: str) -> BuildResult:
        ctx = self.contexts.get(job_id)
        if ctx is None:
            raise LookupError(f"unknown job {job_id}")
        profile = self.profile.get()
        folder = application_folder(job_id, ctx.company, ctx.role)
        base = self._load_base(profile.base_cv_document_id)
        checks: list[GuardCheck] = []
        if isinstance(base, str):
            checks.append(_check("no_base_cv", "block", base))
            return self._finish(job_id, folder, None, None, None, checks, 0, "no_base_cv")
        _base_row, base_tex = base
        base_compiled = await self._compile(base_tex, profile.max_cv_pages)
        attempt = await self._tailor(ctx, base_tex, profile.max_cv_pages, base_compiled)
        checks.extend(attempt.checks)
        if attempt.tex is None:
            return self._finish(job_id, folder, base_tex, base_compiled.pdf if base_compiled else None,
                                base_compiled.pages if base_compiled else None, checks, attempt.fallbacks, "base_used")
        return self._finish(job_id, folder, attempt.tex, attempt.pdf, attempt.pages, checks, attempt.fallbacks, "tailored")

    # -- steps -----------------------------------------------------------------------------------

    def _load_base(self, document_id: int | None) -> tuple[DocumentRow, str] | str:
        if document_id is None:
            return "no base CV has been uploaded"
        row = self.docs.get(document_id)
        if row is None or row.kind != "base_cv_tex":
            return "the base CV is not a LaTeX file (confirm the facts to generate one from your PDF or DOCX)"
        try:
            tex = self.blobs.read(row.path).decode("utf-8")
        except (StorageError, UnicodeDecodeError):
            return "the base CV file could not be read"
        if scan_tex(tex):
            return "the base CV contains LaTeX the sandbox does not allow"
        return row, tex

    async def _compile(self, tex: str, max_pages: int) -> Compiled | None:
        outcome = await asyncio.to_thread(self.render.compile, {"main.tex": tex.encode("utf-8")}, RenderLimits(max_pages=max_pages))
        pdf = outcome.files.get("cv.pdf") if outcome.ok else None
        if pdf is None:
            return None
        return Compiled(pdf, outcome.files.get("text.txt", b"").decode("utf-8", "replace"), outcome.pages or 0)

    async def _tailor(self, ctx, base_tex: str, max_pages: int, base: Compiled | None) -> _Attempt:
        out = _Attempt()
        smap = parse_slots(base_tex)
        confirmed = self.facts.confirmed()
        if not smap.all_slots or not smap.bullet_slots:
            out.checks.append(_check("slots_unsupported", "info", "this CV layout has no editable slots; the base CV is used"))
            return out
        if not confirmed:
            out.checks.append(_check("no_confirmed_facts", "info", "no confirmed facts yet; the base CV is used"))
            return out
        payload = await self._ask(ctx, smap, confirmed, out)
        if payload is None:
            return out
        outcome = gate_payload(payload, smap, confirmed, company=ctx.company, role=ctx.role, posting_text=ctx.posting_text, cfg=self.gate)
        out.checks.extend(outcome.checks)
        out.fallbacks = outcome.fallbacks
        if outcome.unchanged and not outcome.structural_failure:
            out.checks.append(_check("no_changes", "info", "the AI proposed no changes; the base CV is used"))
            return out
        if outcome.use_base:
            out.checks.append(_check("too_many_fallbacks" if not outcome.structural_failure else "structural", "block",
                                     "the tailored CV was rejected; the base CV is used"))
            return out
        try:
            tex = apply_edits(smap, payload_to_edits(smap, outcome.payload))
        except (EditError, ValueError) as exc:
            out.checks.append(_check("edit_failed", "block", str(exc)))
            return out
        problems = check_tex(base_tex, tex) + [v.message for v in scan_tex(tex)]
        if problems:
            out.checks.extend(_check("structural", "block", p) for p in problems[:10])
            return out
        compiled = await self._compile(tex, max_pages)
        if compiled is None:
            out.checks.append(_check("compile_failed", "block", "the tailored CV did not compile within the page cap"))
            return out
        text, pages = compiled.text, compiled.pages
        base_text = base.text if base else None
        email = EMAIL.search(smap.tex)
        found = ats_check(text, pages, max_pages=max_pages, required=[email.group(0)] if email else [], base_text=base_text)
        out.checks.extend(found)
        if blocked(found):
            return out
        out.tex, out.pdf, out.pages = tex, compiled.pdf, pages
        return out

    async def _ask(self, ctx, smap: SlotMap, confirmed, out: _Attempt) -> TailoredCV | None:
        request = prompts.tailor_request(prompt_block(confirmed), smap, ctx.company, ctx.role, ctx.posting_text)
        try:
            result = await self.llm.complete(request)
        except LLMError as err:
            if err.code in FATAL_LLM:
                raise
            out.checks.append(_check("llm_failed", "block", f"the AI call failed ({stored_code(err)}); the base CV is used"))
            return None
        out.checks.append(_check("model_used", "info", f"tailored by {result.model}"))
        try:
            return TailoredCV.model_validate(result.parsed)
        except ValidationError:
            out.checks.append(_check("bad_output", "block", "the model returned an invalid payload; the base CV is used"))
            return None

    def _finish(self, job_id: str, folder: str, tex: str | None, pdf: bytes | None, pages: int | None,
                checks: list[GuardCheck], fallbacks: int, flag: str) -> BuildResult:
        base_used = flag != "tailored"
        report = GuardReport(ok=not base_used, base_used=base_used, fallbacks=fallbacks, pages=pages, checks=checks[:MAX_CHECKS])
        tex_id = pdf_id = None
        if tex is not None:
            tex_id = self._store(job_id, f"{folder}/cv.tex", "tailored_tex", tex.encode("utf-8"), "application/x-tex", report)
        if pdf is not None:
            pdf_id = self._store(job_id, f"{folder}/cv.pdf", "tailored_pdf", pdf, "application/pdf", report)
        self.jobs.mark_prepared(job_id, flag, folder, self.now())
        return BuildResult(job_id=job_id, base_used=base_used, tex_document_id=tex_id, pdf_document_id=pdf_id,
                           guard_report=report, fallbacks=fallbacks)

    def _store(self, job_id: str, path: str, kind: str, data: bytes, mime: str, report: GuardReport) -> int:
        sha, size = self.blobs.write(path, data)
        return self.docs.add(DocumentCreate(job_id=job_id, kind=kind, path=path, sha256=sha, size=size, mime=mime, guard_report=report))
