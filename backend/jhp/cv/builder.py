"""Tailor the user's own CV for one job (ports.CvBuilder): LLM payload -> fact gate -> deterministic render -> guard
-> compile via the render sidecar -> page cap and ATS check -> documents. Any failure falls back to the base CV, whose
PDF is delivered all the same: the PDF is what the user applies with, the .tex is its source.

The model returns fact ids and plain wording only; this module never lets model text reach LaTeX except through
slots.apply_edits (escaped substitution into the user's file).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from contracts.api_models import DocumentCreate
from contracts.models import FactCard, GuardCheck, GuardReport, TailoredCV
from contracts.ports import BuildResult, JobsRepo, LLMError, LLMRouter, ProfileRepo, RenderClient
from pydantic import ValidationError

from jhp.cv import prompts
from jhp.cv.ats_check import ats_check
from jhp.cv.base_cv import BaseCvSource, Compiled, check, compile_tex, page_target
from jhp.cv.cv_guard import check_tex
from jhp.cv.diff import GROUNDED
from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.fact_groups import with_entries
from jhp.cv.fact_gate import GateConfig, blocked, gate_payload
from jhp.cv.facts import FactStore
from jhp.cv.file_names import cv_file_stem
from jhp.cv.latex_policy import scan_tex
from jhp.cv.ports import JobContextProvider
from jhp.cv.slots import EditError, SlotMap, apply_edits, in_slot_spelling, parse_slots, payload_to_edits, without_longer_text
from jhp.cv.workspace import application_folder
from jhp.llm.errors import stored_code

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
FATAL_LLM = frozenset({"budget_stopped", "invalid_key", "no_credit"})
MAX_CHECKS = 200


@dataclass
class _Attempt:
    tex: str | None = None
    checks: list[GuardCheck] = field(default_factory=list)
    fallbacks: int = 0
    compiled: Compiled | None = None


@dataclass(frozen=True)
class _Pages:
    target: int
    cap: int  # the profile's own limit

    def allowed(self, base: Compiled | None) -> int:
        """A tailored CV may not start a page its base does not have."""
        return max(self.target, min(base.pages, self.cap) if base else 0)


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

    async def build(self, job_id: str, *, tailor: bool = True) -> BuildResult:
        """Prepare the CV of one job. `tailor=False` rebuilds the files from the base CV without calling the AI."""
        ctx = self.contexts.get(job_id)
        if ctx is None:
            raise LookupError(f"unknown job {job_id}")
        cards = self.facts.list()
        base = await BaseCvSource(self.render, self.docs, self.blobs, self.profile).load(cards)
        cap = self.profile.get().max_cv_pages
        pages = _Pages(page_target(cards, cap), cap)
        out = _Out(job_id, application_folder(job_id, ctx.company, ctx.role), cv_file_stem(_name(cards), ctx.company, ctx.role), pages)
        if base.tex is None:
            return self._finish(out, None, None, base.checks, 0, "no_base_cv")
        if base.compiled is None or base.substitute:  # tailoring this file could never give a PDF: do not pay for it
            attempt = _Attempt()
        elif not tailor:
            attempt = _Attempt(checks=[check("not_tailored", "info", "rebuilt from the base CV without the AI")])
        else:
            attempt = await self._tailor(ctx, base.tex, with_entries(cards), pages, base.compiled)
        checks = [*base.checks, *attempt.checks]
        if attempt.tex is None:
            return self._finish(out, base.tex, base.compiled, checks, attempt.fallbacks, "base_used")
        return self._finish(out, attempt.tex, attempt.compiled, checks, attempt.fallbacks, "tailored")

    # -- steps -----------------------------------------------------------------------------------

    async def _tailor(self, ctx, base_tex: str, confirmed: list[FactCard], pages: _Pages, base: Compiled) -> _Attempt:
        out = _Attempt()
        smap = parse_slots(base_tex)
        if not smap.bullet_slots:
            out.checks.append(check("slots_unsupported", "info", "this CV layout has no editable slots; the base CV is used"))
            return out
        if not confirmed:
            out.checks.append(check("no_confirmed_facts", "info", "no confirmed facts yet; the base CV is used"))
            return out
        payload = await self._ask(ctx, smap, confirmed, out)
        if payload is None:
            return out
        outcome = gate_payload(in_slot_spelling(payload), smap, confirmed, company=ctx.company, role=ctx.role, posting_text=ctx.posting_text, cfg=self.gate)
        out.checks.extend(outcome.checks)
        out.fallbacks = outcome.fallbacks
        if outcome.unchanged and not outcome.structural_failure:
            out.checks.append(check("no_changes", "info", "the AI proposed no changes; the base CV is used"))
            return out
        if outcome.use_base:
            out.checks.append(check("too_many_fallbacks" if not outcome.structural_failure else "structural", "block",
                                    "the tailored CV was rejected; the base CV is used"))
            return out
        final = outcome.payload
        tex = self._apply(smap, final, out)
        if tex is None:
            return out
        compiled = await self._compile_tailored(tex, out)
        if compiled and compiled.pages > pages.allowed(base):
            shorter = without_longer_text(smap, final)
            short = self._apply(smap, shorter, out)
            if short is not None and short not in (tex, base_tex):
                out.checks.append(check("shortened_to_fit", "info", "longer wording was left out to keep the page count"))
                final, tex, compiled = shorter, short, await self._compile_tailored(short, out)
        if compiled is None:
            return out
        email = EMAIL.search(smap.tex)
        found = ats_check(compiled.text, compiled.pages, max_pages=pages.cap, required=[email.group(0)] if email else [], base_text=base.text)
        out.checks.extend(found)
        if not blocked(found):
            out.tex, out.compiled = tex, compiled
            out.checks.extend(_grounded(smap, final))
        return out

    @staticmethod
    def _apply(smap: SlotMap, payload: TailoredCV, out: _Attempt) -> str | None:
        """The tailored .tex, or None (with the reasons recorded) when it is not a clean edit of the base."""
        try:
            tex = apply_edits(smap, payload_to_edits(smap, payload))
        except (EditError, ValueError) as exc:
            out.checks.append(check("edit_failed", "block", str(exc)))
            return None
        problems = check_tex(smap.tex, tex) + [v.message for v in scan_tex(tex)]
        out.checks.extend(check("structural", "block", p) for p in problems[:10])
        return None if problems else tex

    async def _compile_tailored(self, tex: str, out: _Attempt) -> Compiled | None:
        compiled, code = await compile_tex(self.render, tex)
        if compiled is None:
            out.checks.append(check("compile_failed", "block", f"the tailored CV did not compile ({code})"))
        return compiled

    async def _ask(self, ctx, smap: SlotMap, confirmed, out: _Attempt) -> TailoredCV | None:
        request = prompts.tailor_request(confirmed, smap, ctx.company, ctx.role, ctx.posting_text)
        try:
            result = await self.llm.complete(request)
        except LLMError as err:
            if err.code in FATAL_LLM:
                raise
            out.checks.append(check("llm_failed", "block", f"the AI call failed ({stored_code(err)}); the base CV is used"))
            return None
        out.checks.append(check("model_used", "info", f"tailored by {result.model}"))
        try:
            return TailoredCV.model_validate(result.parsed)
        except ValidationError:
            out.checks.append(check("bad_output", "block", "the model returned an invalid payload; the base CV is used"))
            return None

    def _finish(self, out: _Out, tex: str | None, compiled: Compiled | None, checks: list[GuardCheck], fallbacks: int, flag: str) -> BuildResult:
        base_used = flag != "tailored"
        checks = [*checks[:MAX_CHECKS - 1], _page_check(compiled, out.pages) if compiled else check("no_pdf", "block", "no PDF could be made for this job")]
        report = GuardReport(ok=not base_used, base_used=base_used, fallbacks=fallbacks, pages=compiled.pages if compiled else None, checks=checks)
        tex_id = pdf_id = None
        if tex is not None:
            tex_id = self._store(out, ".tex", "tailored_tex", tex.encode("utf-8"), "application/x-tex", report)
        if compiled is not None:
            pdf_id = self._store(out, ".pdf", "tailored_pdf", compiled.pdf, "application/pdf", report)
        self.jobs.mark_prepared(out.job_id, flag, out.folder, self.now())
        return BuildResult(job_id=out.job_id, base_used=base_used, tex_document_id=tex_id, pdf_document_id=pdf_id,
                           guard_report=report, fallbacks=fallbacks)

    def _store(self, out: _Out, suffix: str, kind: str, data: bytes, mime: str, report: GuardReport) -> int:
        path = f"{out.folder}/{out.stem}{suffix}"
        sha, size = self.blobs.write(path, data)
        return self.docs.add(DocumentCreate(job_id=out.job_id, kind=kind, path=path, sha256=sha, size=size, mime=mime, guard_report=report))


@dataclass(frozen=True)
class _Out:
    """Where the files of one job go."""

    job_id: str
    folder: str
    stem: str
    pages: _Pages


def _grounded(smap: SlotMap, payload: TailoredCV) -> list[GuardCheck]:
    """Which confirmed facts stand behind each accepted rewording (the CV page shows them next to the change)."""
    texts = [*([payload.summary] if payload.summary else []), *(b for e in payload.entries for b in e.bullets)]
    changed = [t for t in texts if (base := smap.slot(t.slot_id or "")) and base.text != t.text]
    return [check(GROUNDED, "info", "facts " + ", ".join(map(str, t.fact_ids)), t.slot_id) for t in changed]


def _name(cards: list[FactCard]) -> str:
    return next((str(c.data["name"]) for c in cards if c.kind == "contact" and c.status == "confirmed" and c.data.get("name")), "")


def _page_check(compiled: Compiled, pages: _Pages) -> GuardCheck:
    n = compiled.pages
    text = f"the PDF has {n} page{'' if n == 1 else 's'}"
    if n > pages.target:
        return check("page_count", "warn", f"{text}, over the target of {pages.target}")
    return check("page_count", "info", text)
