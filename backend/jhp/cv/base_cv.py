"""The CV a job starts from: the user's own .tex, or the one generated from confirmed facts, always with a PDF.

A generated base is rebuilt from the current facts on every build, so an older or outdated one repairs itself. The stored
file always holds every fact; what a job gets is fitted to the page target (jhp.cv.fit). A user's own file is never rewritten: when it does not
compile, the job gets the generated CV instead and the report says why.
"""
from __future__ import annotations

import uuid
from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass, field

from contracts.api_models import DocumentCreate
from contracts.models import FactCard, GuardCheck, Profile
from contracts.ports import ProfileRepo, RenderClient

from jhp.cv.bootstrap import GeneratedCv
from jhp.cv.documents import BlobStore, DocumentRow, DocumentStore, StorageError
from jhp.cv.fact_groups import experience_months
from jhp.cv.fit import Compiled, check, compile_tex, fit, generate_all
from jhp.cv.latex_policy import scan_tex

GENERATED_BASE = "blobs/cv/bootstrap/"  # uploads never land here, whatever the user's file is called
ONE_PAGE_MONTHS = 36
MAX_TARGET_PAGES = 2
DEFAULT_MAX_PAGES: int = Profile.model_fields["max_cv_pages"].default


@dataclass
class BaseCv:
    tex: str | None = None
    compiled: Compiled | None = None
    substitute: bool = False  # the user's own file did not compile and this is the generated CV
    checks: list[GuardCheck] = field(default_factory=list)
    versions: tuple[GeneratedCv, ...] = ()  # a generated CV: the complete one in every layout, to tailor from
    layout: int = 0


def page_target(cards: Sequence[FactCard], max_pages: int) -> int:
    """One page below three years of experience, else two; never more than the profile allows. A profile that allows more
    than the default asks for a longer CV. The default itself says nothing: every profile stores it."""
    if max_pages > DEFAULT_MAX_PAGES:
        return MAX_TARGET_PAGES
    months = experience_months(cards)
    target = 1 if months is not None and 0 < months < ONE_PAGE_MONTHS else MAX_TARGET_PAGES
    return min(target, max_pages)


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
    memo: MutableMapping[tuple[str, int], BaseCv] = field(default_factory=dict)  # the last fitted CV: the same for every job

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
            elif base.versions[0].tex != tex:
                store_generated(self.docs, self.blobs, self.profile, base.versions[0].tex)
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
        try:
            versions = generate_all(cards)
        except ValueError:
            return BaseCv()
        key = (versions[0].tex, target)
        if key in self.memo:
            return self.memo[key]
        fitted = await fit(self.render, versions, target)
        base = BaseCv(fitted.tex, fitted.compiled, checks=fitted.checks if fitted.compiled else [_failed(fitted.code)], versions=versions,
                      layout=fitted.step.layout)
        if base.compiled is not None:
            self.memo.clear()
            self.memo[key] = base
        return base


def _failed(code: str) -> GuardCheck:
    return check("base_compile_failed", "block", f"the base CV did not compile ({code})")
