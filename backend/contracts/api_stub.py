"""Machine-checkable OpenAPI stub of contract A8.

Builds a FastAPI app whose routes are exactly contracts.endpoints.ENDPOINTS,
each answering 501, with the request/response models the contract fixes. It
exists to generate contracts/openapi.json (the frontend's typed client is
generated from it); it is never served by the product.

Regenerate after a contract change:  python -m contracts.api_stub
"""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Body, FastAPI, Path as PathParam, Query
from fastapi.responses import JSONResponse

from contracts import CONTRACT_VERSION, models
from contracts.endpoints import ENDPOINTS, Endpoint

OPENAPI_JSON = Path(__file__).with_name("openapi.json")

JobIdParam = Annotated[str, PathParam(pattern=r"^J-\d{4,}$")]
IntIdParam = Annotated[int, PathParam(ge=1)]
IntegrationName = Literal["alerts", "gmail", "apollo", "tiers"]

# (method, path) -> (request body model or None, response model or None, success status)
MODELS: dict[tuple[str, str], tuple[Any, Any, int]] = {
    ("GET", "/healthz"): (None, models.Health, 200),
    ("GET", "/api/settings"): (None, models.Settings, 200),
    ("PUT", "/api/settings"): (models.Settings, models.Settings, 200),
    ("GET", "/api/secrets"): (None, list[models.SecretInfo], 200),
    ("PUT", "/api/secrets/{name}"): (models.SecretPut, models.SecretInfo, 200),
    ("DELETE", "/api/secrets/{name}"): (None, None, 204),
    ("POST", "/api/export"): (None, models.TaskRef, 202),
    ("POST", "/api/delete-everything"): (models.DeleteEverything, models.TaskRef, 202),
    ("GET", "/api/jobs"): (None, list[models.Job], 200),
    ("GET", "/api/jobs/{id}"): (None, models.Job, 200),
    ("PATCH", "/api/jobs/{id}"): (models.JobPatch, models.Job, 200),
    ("GET", "/api/jobs/{id}/scores"): (None, list[models.ScoreRecord], 200),
    ("GET", "/api/profile"): (None, models.Profile, 200),
    ("PUT", "/api/profile"): (models.Profile, models.Profile, 200),
    ("POST", "/api/wizard/test-ai"): (None, models.TaskRef, 202),
    ("POST", "/api/wizard/test-apollo"): (None, models.TaskRef, 202),
    ("GET", "/api/facts"): (None, list[models.FactCard], 200),
    ("PATCH", "/api/facts/{id}"): (models.FactCard, models.FactCard, 200),
    ("POST", "/api/runs"): (models.RunCreate, models.Run, 202),
    ("GET", "/api/runs"): (None, list[models.Run], 200),
    ("GET", "/api/runs/{id}"): (None, models.Run, 200),
    ("GET", "/api/tasks/{id}"): (None, models.Task, 200),
    ("GET", "/api/usage"): (None, models.UsageSummary, 200),
    ("POST", "/api/ingest/v1/postings"): (models.IngestPosting, models.IngestResponse, 201),
    ("POST", "/api/ingest/v1/events"): (models.IngestEvent, None, 202),
}

INGEST_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing, unknown or revoked ingest token"},
    403: {"description": "Foreign Origin or Host"},
    413: {"description": "Body larger than 512 KB"},
    422: {"model": models.ErrorList, "description": "Schema violation (unknown field, HTML, limits)"},
    429: {"model": models.RetryAfter, "description": "Rate limited (30/min/token, 2 s spacing)"},
}


def _path_parameters(endpoint: Endpoint) -> list[inspect.Parameter]:
    params = []
    if "{id}" in endpoint.path:
        kind = JobIdParam if endpoint.path.startswith("/api/jobs/") else IntIdParam
        params.append(inspect.Parameter("id", inspect.Parameter.KEYWORD_ONLY, annotation=kind))
    if "{name}" in endpoint.path:
        kind = models.SecretName if endpoint.path.startswith("/api/secrets/") else IntegrationName
        params.append(inspect.Parameter("name", inspect.Parameter.KEYWORD_ONLY, annotation=kind))
    return params


def _query_parameters(endpoint: Endpoint) -> list[inspect.Parameter]:
    if (endpoint.method, endpoint.path) != ("GET", "/api/jobs"):
        return []
    kw = inspect.Parameter.KEYWORD_ONLY
    return [
        inspect.Parameter("status", kw, annotation=Annotated[models.JobStatus | None, Query()], default=None),
        inspect.Parameter("min_score", kw, annotation=Annotated[float | None, Query(ge=0, le=5)], default=None),
        inspect.Parameter("q", kw, annotation=Annotated[str | None, Query(max_length=200)], default=None),
        inspect.Parameter("source", kw, annotation=Annotated[str | None, Query(max_length=80)], default=None),
        inspect.Parameter("page", kw, annotation=Annotated[int, Query(ge=1)], default=1),
    ]


def _handler(endpoint: Endpoint, body_model: Any) -> Any:
    async def not_implemented(**_: Any) -> JSONResponse:
        return JSONResponse({"detail": "not implemented"}, status_code=501)

    params = _path_parameters(endpoint) + _query_parameters(endpoint)
    if body_model is not None:
        params.append(inspect.Parameter("body", inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[body_model, Body()]))
    not_implemented.__signature__ = inspect.Signature(params)  # read by FastAPI's dependency resolver
    return not_implemented


def _operation_id(endpoint: Endpoint) -> str:
    slug = endpoint.path.strip("/").replace("{", "").replace("}", "").replace("/", "_").replace("-", "_")
    return f"{endpoint.method.lower()}_{slug}"


def create_stub_app() -> FastAPI:
    app = FastAPI(title="jhp local API (contract stub)", version=CONTRACT_VERSION, docs_url=None, redoc_url=None)
    for endpoint in ENDPOINTS:
        body_model, response_model, status = MODELS.get((endpoint.method, endpoint.path), (None, None, 200))
        responses: dict[int | str, dict[str, Any]] = {501: {"description": "Not implemented in the contract stub"}}
        if endpoint.path.startswith("/api/ingest/v1/"):
            responses.update(INGEST_ERRORS)
        app.add_api_route(
            endpoint.path,
            _handler(endpoint, body_model),
            methods=[endpoint.method],
            response_model=response_model,
            status_code=status,
            summary=endpoint.summary,
            tags=[endpoint.owner],
            operation_id=_operation_id(endpoint),
            responses=responses,
        )
    return app


def build_openapi() -> dict[str, Any]:
    return create_stub_app().openapi()


def render_openapi() -> str:
    return json.dumps(build_openapi(), indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main() -> int:
    OPENAPI_JSON.write_text(render_openapi(), encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {OPENAPI_JSON.name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
