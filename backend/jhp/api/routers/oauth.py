"""Gmail OAuth loopback flow (WP9): start redirects to Google, the callback validates `state` and queues the
code exchange for the worker. The API process makes no outbound call."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse

from jhp.integrations.gmail_oauth import GmailAuthorization, GmailError
from jhp.integrations.wiring import IntegrationServices, get_services

router = APIRouter(tags=["oauth"])
NO_STORE = {"Cache-Control": "no-store"}
_RESULT_PAGE = {"ok": "connecting", "denied": "denied", "invalid": "invalid"}


@router.get("/api/oauth/gmail/start", status_code=307)
def gmail_start(services: Annotated[IntegrationServices, Depends(get_services)]) -> RedirectResponse:
    try:
        url = GmailAuthorization(services).start_authorization()
    except GmailError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return RedirectResponse(url, status_code=307, headers=NO_STORE)


@router.get("/api/oauth/gmail/callback", status_code=303)
def gmail_callback(
    services: Annotated[IntegrationServices, Depends(get_services)],
    state: Annotated[str, Query(min_length=16, max_length=200)],
    code: Annotated[str | None, Query(max_length=2000)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> RedirectResponse:
    outcome = GmailAuthorization(services).receive_callback(state=state, code=code, error=error)
    return RedirectResponse(f"/settings?gmail={_RESULT_PAGE[outcome.result]}", status_code=303, headers=NO_STORE)
