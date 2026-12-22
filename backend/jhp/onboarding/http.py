"""HTTP helpers shared by the WP8 routers: value-free validation errors and the error mapping."""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from jhp.onboarding.profile import ProfileInvalid
from jhp.onboarding.wizard import WizardBlocked, WizardInvalid


def safe_422(errors: list[dict[str, Any]]) -> JSONResponse:
    """422 whose entries hold only `loc` and `msg`: submitted values (a pasted key, say) are never echoed."""
    return JSONResponse(status_code=422, content={"detail": [{"loc": list(e["loc"]), "msg": str(e["msg"])} for e in errors]})


class OnboardingRoute(APIRoute):
    """Maps the package's exceptions to responses and strips input values from FastAPI's own 422 body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                return safe_422([{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()])
            except (WizardInvalid, ProfileInvalid) as exc:
                return safe_422(exc.errors)
            except WizardBlocked as exc:
                return JSONResponse(status_code=409, content={"detail": {"reasons": exc.reasons}})

        return handler
