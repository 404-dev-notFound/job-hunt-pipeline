"""FastAPI application (WP0 stub; WP1 owns this file from Wave 1).

Seam: every module in jhp/api/routers/ that exposes `router` (an APIRouter)
is included automatically, so packages never edit this file to add routes.
WP1 adds the Host/Origin/CSRF guards, CSP and the settings-backed routes.
"""
from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

from fastapi import APIRouter, FastAPI

from jhp import __version__
from jhp.api import routers as routers_package


def discover_routers(package: ModuleType = routers_package) -> list[APIRouter]:
    """Import every module of `package` and return the APIRouter each exposes as `router`, in name order."""
    found: list[APIRouter] = []
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        router = getattr(module, "router", None)
        if isinstance(router, APIRouter):
            found.append(router)
    return found


def create_app() -> FastAPI:
    app = FastAPI(title="jhp", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    for router in discover_routers():
        app.include_router(router)
    return app


app = create_app()
