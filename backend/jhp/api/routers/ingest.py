"""Ingest API (/api/ingest/v1/*, bearer token + Origin binding) and ingest-token management (WP9)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from contracts.api_models import IngestTokenCreate, IngestTokenCreated, IngestTokenInfo
from contracts.models import MAX_INGEST_BODY_BYTES
from jhp.integrations.ingest_api import GatewayResponse, IngestGateway
from jhp.integrations.store import EventLog
from jhp.integrations.tokens import IngestTokenStore, TokenLimitError
from jhp.integrations.wiring import IntegrationServices, get_services

router = APIRouter(tags=["ingest"])


def _gateway(request: Request, services: IntegrationServices) -> IngestGateway:
    gateway = getattr(request.app.state, "ingest_gateway", None)
    if gateway is None:
        gateway = request.app.state.ingest_gateway = IngestGateway(services)
    return gateway


def _render(result: GatewayResponse, cors: dict[str, str]) -> Response:
    headers = {**result.headers, **cors, "Cache-Control": "no-store"}
    if result.body is None:
        return Response(status_code=result.status, headers=headers)
    return JSONResponse(result.body, status_code=result.status, headers=headers)


async def _read_body(request: Request) -> bytes | None:
    """The request body, or None when it exceeds the cap (declared or streamed)."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_INGEST_BODY_BYTES):
        return None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_INGEST_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def _ingest(request: Request, services: IntegrationServices, posting: bool) -> Response:
    gateway = _gateway(request, services)
    origin = request.headers.get("origin")
    cors = gateway.cors_headers(origin)
    outcome = gateway.precheck(request.headers.get("host"), origin, request.headers.get("authorization"), posting)
    if isinstance(outcome, GatewayResponse):
        return _render(outcome, cors)
    if (request.headers.get("content-type") or "").split(";")[0].strip().lower() != "application/json":
        return _render(GatewayResponse(415, {"errors": ["Content-Type must be application/json"]}), cors)
    body = await _read_body(request)
    if body is None:
        return _render(GatewayResponse(413, {"errors": ["body too large"]}), cors)
    handler = gateway.handle_posting if posting else gateway.handle_event
    return _render(handler(outcome, body), cors)


@router.post("/api/ingest/v1/postings")
async def ingest_posting(request: Request, services: Annotated[IntegrationServices, Depends(get_services)]) -> Response:
    return await _ingest(request, services, posting=True)


@router.post("/api/ingest/v1/events")
async def ingest_event(request: Request, services: Annotated[IntegrationServices, Depends(get_services)]) -> Response:
    return await _ingest(request, services, posting=False)


@router.options("/api/ingest/v1/postings")
@router.options("/api/ingest/v1/events")
def ingest_preflight(request: Request, services: Annotated[IntegrationServices, Depends(get_services)]) -> Response:
    return _render(_gateway(request, services).preflight(request.headers.get("origin"), request.headers.get("host")), {})


# ----------------------------------------------------------------------------------- token management (normal guards)

@router.post("/api/ingest-tokens", response_model=IngestTokenCreated, status_code=201)
def create_token(body: IngestTokenCreate, services: Annotated[IntegrationServices, Depends(get_services)]) -> Response:
    store = IngestTokenStore(services.engine, services.clock)
    try:
        created = store.issue(body.label, body.client, body.expires_at)
    except TokenLimitError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    EventLog(services.engine, services.clock).add("ingest_token_created", "ingest_token", str(created.id), {"client": body.client})
    return JSONResponse(created.model_dump(mode="json"), status_code=201, headers={"Cache-Control": "no-store"})


@router.get("/api/ingest-tokens", response_model=list[IngestTokenInfo])
def list_tokens(services: Annotated[IntegrationServices, Depends(get_services)]) -> list[IngestTokenInfo]:
    return IngestTokenStore(services.engine, services.clock).list()


@router.delete("/api/ingest-tokens/{token_id}", status_code=204)
def revoke_token(token_id: int, services: Annotated[IntegrationServices, Depends(get_services)]) -> Response:
    if not IngestTokenStore(services.engine, services.clock).revoke(token_id):
        raise HTTPException(status_code=404, detail="no such active token")
    EventLog(services.engine, services.clock).add("ingest_token_revoked", "ingest_token", str(token_id), None)
    return Response(status_code=204)
