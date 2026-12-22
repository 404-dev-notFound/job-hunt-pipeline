"""GET /healthz, /api/time, /api/version and the access-token session (POST/DELETE /api/session)."""
from __future__ import annotations

import hmac
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select

from contracts import CONTRACT_VERSION, tables
from contracts.api_models import TimeInfo, VersionInfo
from contracts.models import Health
from jhp import __version__
from jhp.api.deps import ServicesDep
from jhp.api.guards import ACCESS_COOKIE
from jhp.db.engine import read_connection

router = APIRouter()
COOKIE_MAX_AGE_S = 30 * 24 * 3600
SCANNER_PROTOCOL = 1
INGEST_SCHEMA = 1
SPOOL_SCHEMA = 1


class SessionLogin(BaseModel):
    """Body of POST /api/session: the access token from the login link (`#access=...`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    token: SecretStr = Field(min_length=10, max_length=200)


@router.get("/healthz", response_model=Health)
def healthz() -> Health:
    return Health(status="ok", version=__version__)


def _schedule_zone(services) -> tuple[str, ZoneInfo]:
    with read_connection(services.engine) as conn:
        name = conn.execute(select(tables.schedule.c.tz).where(tables.schedule.c.id == 1)).scalar()
    try:
        return (name, ZoneInfo(name)) if name else ("UTC", ZoneInfo("UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC", ZoneInfo("UTC")


@router.get("/api/time", response_model=TimeInfo)
def server_time(services: ServicesDep) -> TimeInfo:
    name, zone = _schedule_zone(services)
    now = datetime.now(UTC)
    offset = now.astimezone(zone).utcoffset()
    return TimeInfo(now=now, tz=name, utc_offset_minutes=int(offset.total_seconds() // 60) if offset else 0)


@router.get("/api/version", response_model=VersionInfo)
def version() -> VersionInfo:
    return VersionInfo(app_version=__version__, contract_version=CONTRACT_VERSION, scanner_protocol=SCANNER_PROTOCOL,
                       ingest_schema=INGEST_SCHEMA, spool_schema=SPOOL_SCHEMA)


@router.post("/api/session", status_code=204)
def login(body: SessionLogin, request: Request) -> Response:
    """Exchange the access token for an HttpOnly SameSite=Strict cookie (needed for downloads and the SSE stream).

    Strict, so the Gmail OAuth return (a cross-site navigation) does not carry it: WP9's callback must authenticate by
    the single-use, short-lived, server-stored `state` (+PKCE) and then redirect into the app.
    """
    expected = getattr(request.app.state, "access_token", None)
    if not expected or not hmac.compare_digest(body.token.get_secret_value().encode("utf-8"), expected.encode("utf-8")):
        return Response(status_code=401, content='{"detail":"invalid access token"}', media_type="application/json")
    out = Response(status_code=204)
    # SameSite=Lax (not Strict) so the Gmail OAuth redirect back from Google still carries the cookie.
    out.set_cookie(ACCESS_COOKIE, expected, max_age=COOKIE_MAX_AGE_S, path="/", httponly=True, samesite="strict")
    return out


@router.delete("/api/session", status_code=204)
def logout() -> Response:
    out = Response(status_code=204)
    out.delete_cookie(ACCESS_COOKIE, path="/", httponly=True, samesite="strict")
    return out
