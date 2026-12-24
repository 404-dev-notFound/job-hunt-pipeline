"""WP5 routes (contract A8): CV upload, fact cards, base CV info, tailored CV diff, guard report, reviewed flag.

The api never compiles or parses LaTeX/PDF itself: upload stores the file and queues a `parse_cv` task for the worker.
"""
from __future__ import annotations

import re
import threading
import uuid
from typing import Annotated

from contracts import api_models as api
from contracts.api_models import DocumentCreate
from contracts.models import FactCard, FactPatch, GuardReport, Job
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi import Path as PathParam

from jhp.cv.bootstrap import bootstrap_base_tex
from jhp.cv.deps import CvApiServices, get_services
from jhp.cv.diff import compute_diff
from jhp.cv.documents import DocumentRow, StorageError
from jhp.cv.facts import FactError, apply_patch
from jhp.cv.latex_policy import scan_tex
from jhp.cv.slots import parse_slots

router = APIRouter(tags=["cv"])

MAX_CV_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED = {".tex": "base_cv_tex", ".pdf": "cv_upload", ".docx": "cv_upload"}
MIMES = {".tex": "application/x-tex", ".pdf": "application/pdf",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
JobIdParam = Annotated[str, PathParam(pattern=r"^J-\d{4,}$")]
IntIdParam = Annotated[int, PathParam(ge=1)]
Services = Annotated[CvApiServices, Depends(get_services)]
GENERATED_BASE = "blobs/cv/bootstrap/"  # uploads never land here, whatever the user's file is called
_bootstrap_lock = threading.Lock()  # sync routes run in threads: the newest facts must win


def _safe_stem(filename: str) -> str:
    stem = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower()
    return re.sub(r"[^a-z0-9_-]+", "-", stem).strip("-")[:40] or "cv"


def _validate_upload(ext: str, data: bytes) -> None:
    if not data:
        raise HTTPException(422, "the file is empty")
    if ext == ".pdf" and not data.startswith(b"%PDF-"):
        raise HTTPException(422, "this is not a PDF file")
    if ext == ".docx" and not data.startswith(b"PK\x03\x04"):
        raise HTTPException(422, "this is not a Word (.docx) file")
    if ext == ".tex":
        violations = scan_tex(data)
        if violations:
            raise HTTPException(422, f"this LaTeX file cannot be used: {violations[0].message}")
        if not parse_slots(data.decode("utf-8")).bullet_slots:
            raise HTTPException(422, "no editable bullets were found in this LaTeX file")


@router.post("/api/cv/upload", status_code=202, response_model=api.CvUploadAccepted)
async def upload_cv(svc: Services, file: Annotated[UploadFile, File()]) -> api.CvUploadAccepted:
    name = file.filename or ""
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED:
        raise HTTPException(415, "upload a .tex, .pdf or .docx file")
    data = await file.read(MAX_CV_UPLOAD_BYTES + 1)
    if len(data) > MAX_CV_UPLOAD_BYTES:
        raise HTTPException(413, "the file is larger than 5 MB")
    _validate_upload(ext, data)
    rel = f"blobs/cv/{uuid.uuid4().hex[:8]}-{_safe_stem(name)}{ext}"
    try:
        sha, size = svc.blobs.write(rel, data)
    except StorageError as exc:
        raise HTTPException(500, "the file could not be stored") from exc
    doc_id = svc.docs.add(DocumentCreate(job_id=None, kind=ALLOWED[ext], path=rel, sha256=sha, size=size, mime=MIMES[ext]))
    svc.profile.set_base_cv_document(doc_id)
    return api.CvUploadAccepted(document_id=doc_id, task_id=svc.tasks.enqueue_parse_cv(doc_id))


@router.get("/api/facts", response_model=list[FactCard])
def list_facts(svc: Services) -> list[FactCard]:
    return svc.facts.list()


@router.patch("/api/facts/{id}", response_model=FactCard)
def patch_fact(id: IntIdParam, patch: FactPatch, svc: Services) -> FactCard:
    card = svc.facts.get(id)
    if card is None:
        raise HTTPException(404, "fact not found")
    try:
        updated = apply_patch(card, patch, svc.now())
    except FactError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    svc.facts.save(updated)
    _refresh_after_patch(svc, in_cv_changed=(card.status, card.data) != (updated.status, updated.data)
                         and "confirmed" in (card.status, updated.status))
    return svc.facts.get(id) or updated


@router.post("/api/facts/confirm-all", response_model=api.ConfirmAllResult)
def confirm_all(svc: Services) -> api.ConfirmAllResult:
    confirmed = svc.facts.confirm_all(svc.now())
    _refresh_bootstrap(svc)
    return api.ConfirmAllResult(confirmed=confirmed)


def _current_base(svc: CvApiServices) -> DocumentRow | None:
    base_id = svc.profile.get().base_cv_document_id
    return svc.docs.get(base_id) if base_id else None


def _is_generated(base: DocumentRow) -> bool:
    return base.path.startswith(GENERATED_BASE)


def _refresh_after_patch(svc: CvApiServices, in_cv_changed: bool) -> None:
    """Facts checked one by one: build the first base .tex when none is left to check, then follow every change."""
    base = _current_base(svc)
    if base is None:
        return
    if base.kind == "cv_upload":
        due = not any(c.provenance != "user_cannot_confirm" for c in svc.facts.list("unverified"))
    else:
        due = in_cv_changed
    if due:
        _refresh_bootstrap(svc)


def _refresh_bootstrap(svc: CvApiServices) -> None:
    """PDF/DOCX users get a base .tex once their facts are confirmed (and again while it is still the generated one)."""
    with _bootstrap_lock:
        base = _current_base(svc)
        if base is not None and (base.kind == "cv_upload" or _is_generated(base)):
            _write_bootstrap(svc)


def _write_bootstrap(svc: CvApiServices) -> None:
    try:
        tex = bootstrap_base_tex(svc.facts.confirmed())
    except ValueError:
        return
    rel = f"{GENERATED_BASE}{uuid.uuid4().hex[:8]}-bootstrap.tex"
    sha, size = svc.blobs.write(rel, tex.encode("utf-8"))
    svc.profile.set_base_cv_document(svc.docs.add(DocumentCreate(job_id=None, kind="base_cv_tex", path=rel, sha256=sha, size=size,
                                                                 mime="application/x-tex")))


@router.get("/api/cv/base", response_model=api.BaseCvInfo)
def base_cv(svc: Services) -> api.BaseCvInfo:
    base_id = svc.profile.get().base_cv_document_id
    row = svc.docs.get(base_id) if base_id else None
    if row is None or row.kind not in {"base_cv_tex", "cv_upload"}:
        raise HTTPException(404, "no base CV has been uploaded")
    slots = 0
    if row.kind == "base_cv_tex":
        try:
            slots = len(parse_slots(svc.blobs.read(row.path).decode("utf-8")).all_slots)
        except (StorageError, UnicodeDecodeError):
            slots = 0
    return api.BaseCvInfo(document_id=row.id, kind=row.kind, file_name=row.file_name, slots=slots,
                          bootstrap=_is_generated(row), uploaded_at=row.created_at)


@router.get("/api/jobs/{id}/cv/diff", response_model=api.CvDiff)
def cv_diff(id: JobIdParam, svc: Services) -> api.CvDiff:
    tailored = svc.docs.latest("tailored_tex", id)
    base_id = svc.profile.get().base_cv_document_id
    base = svc.docs.get(base_id) if base_id else None
    if tailored is None or base is None or base.kind != "base_cv_tex":
        raise HTTPException(404, "no tailored CV for this job")
    base_used = bool(tailored.guard_report and tailored.guard_report.base_used)
    changes = []
    if not base_used:
        try:
            changes = compute_diff(svc.blobs.read(base.path).decode("utf-8"), svc.blobs.read(tailored.path).decode("utf-8"))
        except (StorageError, UnicodeDecodeError) as exc:
            raise HTTPException(404, "the CV files are missing") from exc
    return api.CvDiff(job_id=id, base_document_id=base.id, tailored_document_id=None if base_used else tailored.id,
                      base_used=base_used, changes=changes)


@router.get("/api/jobs/{id}/guard-report", response_model=GuardReport)
def guard_report(id: JobIdParam, svc: Services) -> GuardReport:
    doc = svc.docs.latest("tailored_tex", id) or svc.docs.latest("tailored_pdf", id)
    if doc is None or doc.guard_report is None:
        raise HTTPException(404, "no guard report for this job")
    return doc.guard_report


@router.post("/api/jobs/{id}/reviewed", response_model=Job)
def mark_reviewed(id: JobIdParam, svc: Services) -> Job:
    if svc.job_reader.get_job(id) is None:
        raise HTTPException(404, "job not found")
    svc.jobs.mark_reviewed(id, svc.now())
    job = svc.job_reader.get_job(id)
    if job is None:
        raise HTTPException(404, "job not found")
    return job
