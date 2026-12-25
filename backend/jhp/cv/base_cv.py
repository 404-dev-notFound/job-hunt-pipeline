"""The CV a job starts from: the user's own .tex, or the one generated from confirmed facts, always with a PDF.

A generated base is rebuilt from the current facts on every build, so an older or outdated one repairs itself. It is
laid out in the roomiest density that fits the page target. A user's own file is never rewritten: when it does not
compile, the job gets the generated CV instead and the report says why.
"""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from contracts.api_models import DocumentCreate
from contracts.models import FactCard, GuardCheck, RenderLimits
from contracts.ports import ProfileRepo, RenderClient

from jhp.cv.bootstrap import DENSITIES, bootstrap_base_tex
from jhp.cv.documents import BlobStore, DocumentRow, DocumentStore, StorageError
from jhp.cv.fact_groups import experience_months
from jhp.cv.latex_policy import scan_tex

GENERATED_BASE = "blobs/cv/bootstrap/"  # uploads never land here, whatever the user's file is called
ONE_PAGE_MONTHS = 36
MAX_TARGET_PAGES = 2
RENDER_PAGES = 10  # the sidecar's own ceiling: a CV over the user's cap is still delivered, with a warning


def check(code: str, severity: str, message: str, slot_id: str | None = None) -> GuardCheck:
    return GuardCheck(code=code, severity=severity, message=message[:300], slot_id=slot_id)


@dataclass(frozen=True)
class Compiled:
    """A compile result as the render sidecar reports it: the PDF, its text layer (read in the sandbox) and page count."""

    pdf: bytes
    text: str
    pages: int


@dataclass
class BaseCv:
    tex: str | None = None
    compiled: Compiled | None = None
    substitute: bool = False  # the user's own file did not compile and this is the generated CV
    checks: list[GuardCheck] = field(default_factory=list)


def page_target(cards: Sequence[FactCard], max_pages: int) -> int:
    """One page below three years of experience, else two; never more than the profile allows."""
    months = experience_months(cards)
    target = 1 if months is not None and 0 < months < ONE_PAGE_MONTHS else MAX_TARGET_PAGES
    return min(target, max_pages)


async def compile_tex(render: RenderClient, tex: str) -> tuple[Compiled | None, str]:
    """(result, '') or (None, machine code). The TeX log stays out: it quotes the CV."""
    outcome = await asyncio.to_thread(render.compile, {"main.tex": tex.encode("utf-8")}, RenderLimits(max_pages=RENDER_PAGES))
    pdf = outcome.files.get("cv.pdf") if outcome.ok else None
    if pdf is None:
        return None, outcome.error_code or "no_output"
    return Compiled(pdf, outcome.files.get("text.txt", b"").decode("utf-8", "replace"), outcome.pages or 0), ""


def read_base(docs: DocumentStore, blobs: BlobStore, document_id: int | None) -> tuple[DocumentRow, str] | str:
    """The stored base .tex, or the reason there is none."""
    if document_id is None:
        return "no base CV has been uploaded"
    row = docs.get(document_id)
    if row is None or row.kind != "base_cv_tex":
        return "the base CV is not a LaTeX file (confirm the facts to generate one from your PDF or DOCX)"
    try:
        tex = blobs.read(row.path).decode("utf-8")
    except (StorageError, UnicodeDecodeError):
        return "the base CV file could not be read"
    if scan_tex(tex):
        return "the base CV contains LaTeX the sandbox does not allow"
    return row, tex


def store_generated(docs: DocumentStore, blobs: BlobStore, profile: ProfileRepo, tex: str) -> None:
    rel = f"{GENERATED_BASE}{uuid.uuid4().hex[:8]}-bootstrap.tex"
    sha, size = blobs.write(rel, tex.encode("utf-8"))
    profile.set_base_cv_document(docs.add(DocumentCreate(job_id=None, kind="base_cv_tex", path=rel, sha256=sha, size=size, mime="application/x-tex")))


@dataclass(frozen=True)
class BaseCvSource:
    render: RenderClient
    docs: DocumentStore
    blobs: BlobStore
    profile: ProfileRepo

    async def load(self, cards: Sequence[FactCard]) -> BaseCv:
        profile = self.profile.get()
        found = read_base(self.docs, self.blobs, profile.base_cv_document_id)
        if isinstance(found, str):
            return BaseCv(checks=[check("no_base_cv", "block", found)])
        row, tex = found
        target = page_target(cards, profile.max_cv_pages)
        if row.path.startswith(GENERATED_BASE):
            base = await self._generated(cards, target)
            if base.tex is None:  # no confirmed name any more: keep what is stored
                base = await self._as_is(tex)
            elif base.tex != tex:
                store_generated(self.docs, self.blobs, self.profile, base.tex)
            return base
        base = await self._as_is(tex)
        if base.compiled is not None:
            return base
        other = await self._generated(cards, target)
        if other.compiled is None:
            return base
        note = check("generated_cv_used", "warn", "your LaTeX file did not compile here; this PDF was built from your confirmed facts")
        return BaseCv(other.tex, other.compiled, True, [*base.checks, note])

    async def _as_is(self, tex: str) -> BaseCv:
        compiled, code = await compile_tex(self.render, tex)
        return BaseCv(tex, compiled, checks=[] if compiled else [_failed(code)])

    async def _generated(self, cards: Sequence[FactCard], target: int) -> BaseCv:
        best, code = BaseCv(), ""
        for density in DENSITIES:
            try:
                tex = bootstrap_base_tex(cards, density)
            except ValueError:
                return BaseCv()
            compiled, code = await compile_tex(self.render, tex)
            if best.tex is None or (compiled and (best.compiled is None or compiled.pages < best.compiled.pages)):
                best = BaseCv(tex, compiled)
            if compiled and compiled.pages <= target:
                break
        return best if best.compiled else BaseCv(best.tex, None, checks=[_failed(code)])


def _failed(code: str) -> GuardCheck:
    return check("base_compile_failed", "block", f"the base CV did not compile ({code})")
