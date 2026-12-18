"""Documents of a job and the download endpoint.

Files are served only through jhp.core.sandbox.open_contained (no symlink is followed, even in the
middle of the path). A stored path starting with `blobs/` is relative to JHP_DATA_DIR (the `blobs` directory itself is opened without following symlinks), any other
path is relative to JHP_WORKSPACE_DIR. Always an attachment, never rendered inline.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from contracts.api_models import DocumentInfo
from jhp.api.deps import IntIdParam, JobIdParam, ServicesDep
from jhp.db.documents_repo import locate
from jhp.core.sandbox import SandboxError, open_contained, safe_download_name

router = APIRouter()


@router.get("/api/jobs/{id}/documents", response_model=list[DocumentInfo])
def job_documents(id: JobIdParam, services: ServicesDep) -> list[DocumentInfo]:
    return services.documents.list_for_job(id)


@router.get("/api/documents/{id}/download")
def download_document(id: IntIdParam, services: ServicesDep) -> StreamingResponse:
    document = services.documents.get(id)
    if document is None:
        raise HTTPException(status_code=404, detail="not found")
    root, relative = locate(services.config, document.path)
    try:
        opened = open_contained(root, relative)
    except SandboxError as exc:
        raise HTTPException(status_code=404, detail="not found") from exc
    name = safe_download_name(opened.name)
    headers = {
        "Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{quote(name)}",
        "Content-Length": str(opened.size),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    return StreamingResponse(opened.read_chunks(), media_type="application/octet-stream", headers=headers)
