"""FastAPI application factory (WP1).

Seam: every module in jhp/api/routers/ that exposes `router` (an APIRouter) is included
automatically, so packages never edit this file to add routes. The guards (Host, Origin/CSRF,
access token, body caps, security headers) are ASGI middleware, so they run before routing.
The lifespan opens the database (migrations, key check) and refuses to start when master.key does not
match the stored data. No outbound network code is reachable from this package (scripts/check_egress.py).
"""
from __future__ import annotations

import importlib
import pkgutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from jhp import __version__
from jhp.api import routers as routers_package
from jhp.api.guards import GuardMiddleware
from jhp.api.routers.scores import build_router as build_scores_router
from jhp.api.spa import mount_spa
from jhp.api.wiring import unwire_api, wire_api
from jhp.core.config import AppConfig, load_config
from jhp.core.redaction import configure_logging
from jhp.db.bootstrap import open_services
from jhp.db.errors import ConflictError, NotFoundError
from jhp.db.settings_repo import SettingsError

def discover_routers(package: ModuleType = routers_package) -> list[APIRouter]:
    """Import every module of `package` and return the APIRouter each exposes as `router`, in name order."""
    found: list[APIRouter] = []
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        router = getattr(module, "router", None)
        if isinstance(router, APIRouter):
            found.append(router)
    return found


def _json(status: int, detail: object) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Report where and why, never what was sent: the body may hold a key or CV text."""
    errors = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")} for e in exc.errors()]
    return _json(422, errors)


async def _not_found(_: Request, exc: NotFoundError) -> JSONResponse:
    return _json(404, "not found")


async def _conflict(_: Request, exc: ConflictError) -> JSONResponse:
    return _json(409, str(exc))


async def _bad_settings(_: Request, exc: SettingsError) -> JSONResponse:
    return _json(422, str(exc))


def _engine(app: FastAPI):
    engine = getattr(app.state, "engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="service is starting")
    return engine


def create_app(config: AppConfig | None = None, static_dir: Path | None = None) -> FastAPI:
    config = config or load_config()
    configure_logging(config.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        services = open_services(config)
        app.state.services = services
        app.state.access_token = services.access_token
        wire_api(app, services)
        try:
            yield
        finally:
            unwire_api(app)
            app.state.access_token = None
            app.state.services = None
            services.close()

    app = FastAPI(title="jhp", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.config = config
    app.state.services = None
    app.state.access_token = None
    app.add_middleware(GuardMiddleware, config=config)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(NotFoundError, _not_found)
    app.add_exception_handler(ConflictError, _conflict)
    app.add_exception_handler(SettingsError, _bad_settings)
    for router in discover_routers():
        app.include_router(router)
    app.include_router(build_scores_router(lambda: _engine(app)))  # WP3: score history and the verified evaluation
    mount_spa(app, static_dir)  # last: the catch-all must never shadow a route
    return app


app = create_app()
