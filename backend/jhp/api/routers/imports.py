"""POST /api/import/eml, /api/import/csv and /api/paste (WP9, T0). The API makes no outbound call here."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from contracts.api_models import ImportResult, PasteAccepted, PasteRequest
from jhp.integrations.csv_import import MAX_CSV_BYTES
from jhp.integrations.eml import MAX_EML_BYTES
from jhp.integrations.paste import PasteError
from jhp.integrations.services import MAX_EML_FILES, SourceImporter
from jhp.integrations.wiring import IntegrationServices, get_services

router = APIRouter(tags=["integrations"])
MAX_MULTIPART_OVERHEAD = 64 * 1024
MAX_EML_REQUEST_BYTES = MAX_EML_FILES * MAX_EML_BYTES + MAX_MULTIPART_OVERHEAD


def _check_declared_length(request: Request, limit: int) -> None:
    """Refuse oversize uploads from Content-Length before the multipart body is parsed and spooled."""
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required")
    if not declared.isdigit() or int(declared) > limit:
        raise HTTPException(status_code=413, detail="upload too large")


async def _read_capped(upload: UploadFile, limit: int) -> bytes:
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail="file too large")
    return data


def _importer(services: IntegrationServices) -> SourceImporter:
    return SourceImporter(services.engine, services.clock)


@router.post("/api/import/eml", response_model=ImportResult)
async def import_eml(
    request: Request,
    files: Annotated[list[UploadFile], File()],
    services: Annotated[IntegrationServices, Depends(get_services)],
) -> ImportResult:
    _check_declared_length(request, MAX_EML_REQUEST_BYTES)
    loaded = [(upload.filename or "mail.eml", await _read_capped(upload, MAX_EML_BYTES)) for upload in files[:MAX_EML_FILES]]
    return _importer(services).import_eml(loaded + [("", b"")] * max(0, len(files) - MAX_EML_FILES))


@router.post("/api/import/csv", response_model=ImportResult)
async def import_csv(
    request: Request,
    file: Annotated[UploadFile, File()],
    services: Annotated[IntegrationServices, Depends(get_services)],
) -> ImportResult:
    _check_declared_length(request, MAX_CSV_BYTES + MAX_MULTIPART_OVERHEAD)
    return _importer(services).import_csv(await _read_capped(file, MAX_CSV_BYTES))


@router.post("/api/paste", response_model=PasteAccepted, status_code=202)
def paste(body: PasteRequest, services: Annotated[IntegrationServices, Depends(get_services)]) -> PasteAccepted:
    importer = _importer(services)
    try:
        return importer.paste_text(body.text) if body.text is not None else importer.paste_url(body.url or "")
    except (PasteError, ValueError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
