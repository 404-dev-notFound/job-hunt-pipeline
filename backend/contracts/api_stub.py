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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, FastAPI, File, Path as PathParam, Query, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response

from contracts import CONTRACT_VERSION, api_models as api, models
from contracts.endpoints import ENDPOINTS, Endpoint

OPENAPI_JSON = Path(__file__).with_name("openapi.json")

JobIdParam = Annotated[str, PathParam(pattern=r"^J-\d{4,}$")]
IntIdParam = Annotated[int, PathParam(ge=1)]
IntegrationName = models.IntegrationName
MAX_CV_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_IMPORT_FILES = 50


@dataclass(frozen=True)
class Multipart:
    """A multipart/form-data body: (field name, many files?)."""

    fields: tuple[tuple[str, bool], ...]


# (method, path) -> (request body model or None, response model or None, success status)
MODELS: dict[tuple[str, str], tuple[Any, Any, int]] = {
    ("GET", "/healthz"): (None, models.Health, 200),
    ("POST", "/api/session"): (api.SessionLogin, None, 204),
    ("DELETE", "/api/session"): (None, None, 204),
    ("GET", "/api/time"): (None, api.TimeInfo, 200),
    ("GET", "/api/version"): (None, api.VersionInfo, 200),
    ("GET", "/api/settings"): (None, models.Settings, 200),
    ("PUT", "/api/settings"): (models.SettingsUpdate, models.Settings, 200),
    ("GET", "/api/secrets"): (None, list[models.SecretInfo], 200),
    ("PUT", "/api/secrets/{name}"): (models.SecretPut, models.SecretInfo, 200),
    ("DELETE", "/api/secrets/{name}"): (None, None, 204),
    ("POST", "/api/export"): (None, models.TaskRef, 202),
    ("POST", "/api/delete-everything"): (models.DeleteEverything, models.TaskRef, 202),
    ("GET", "/api/network-log"): (None, list[api.NetworkLogEntry], 200),
    ("GET", "/api/jobs"): (None, api.JobsPage, 200),
    ("GET", "/api/jobs/{id}"): (None, models.Job, 200),
    ("PATCH", "/api/jobs/{id}"): (models.JobPatch, models.Job, 200),
    ("GET", "/api/jobs/{id}/events"): (None, list[api.StatusEvent], 200),
    ("GET", "/api/jobs/{id}/documents"): (None, list[api.DocumentInfo], 200),
    ("GET", "/api/documents/{id}/download"): (None, None, 200),
    ("GET", "/api/jobs/{id}/contacts"): (None, list[api.Contact], 200),
    ("GET", "/api/jobs/{id}/activity"): (None, list[api.JobActivity], 200),
    ("GET", "/api/jobs/{id}/follow-up"): (None, api.FollowUp | None, 200),
    ("PUT", "/api/jobs/{id}/follow-up"): (api.FollowUpSchedule, api.FollowUp, 200),
    ("PATCH", "/api/jobs/{id}/follow-up"): (api.FollowUpAction, api.FollowUp, 200),
    ("POST", "/api/jobs/{id}/contacts"): (api.ContactCreate, api.Contact, 201),
    ("DELETE", "/api/contacts/{id}"): (None, None, 204),
    ("GET", "/api/jobs/{id}/scores"): (None, list[models.JobScore], 200),
    ("GET", "/api/jobs/{id}/evaluation"): (None, models.VerifiedEvaluation, 200),
    ("GET", "/api/profile"): (None, models.Profile, 200),
    ("PUT", "/api/profile"): (models.ProfileUpdate, models.Profile, 200),
    ("GET", "/api/templates"): (None, list[api.JobTypeTemplate], 200),
    ("GET", "/api/wizard"): (None, models.WizardState, 200),
    ("PUT", "/api/wizard"): (models.WizardState, models.WizardState, 200),
    ("POST", "/api/wizard/test-ai"): (None, models.TaskRef, 202),
    ("POST", "/api/wizard/test-apollo"): (None, models.TaskRef, 202),
    ("POST", "/api/cv/upload"): (Multipart((("file", False),)), api.CvUploadAccepted, 202),
    ("GET", "/api/facts"): (None, list[models.FactCard], 200),
    ("PATCH", "/api/facts/{id}"): (models.FactPatch, models.FactCard, 200),
    ("POST", "/api/facts/confirm-all"): (None, api.ConfirmAllResult, 200),
    ("GET", "/api/cv/base"): (None, api.BaseCvInfo, 200),
    ("GET", "/api/jobs/{id}/cv/diff"): (None, api.CvDiff, 200),
    ("GET", "/api/jobs/{id}/guard-report"): (None, models.GuardReport, 200),
    ("POST", "/api/jobs/{id}/reviewed"): (None, models.Job, 200),
    ("GET", "/api/cv/decisions"): (None, api.CvDecisions, 200),
    ("PUT", "/api/cv/decisions"): (api.CvDecisionsUpdate, api.CvDecisions, 200),
    ("GET", "/api/schedule"): (None, api.Schedule, 200),
    ("PUT", "/api/schedule"): (api.ScheduleUpdate, api.Schedule, 200),
    ("POST", "/api/runs"): (models.RunCreate, models.Run, 202),
    ("GET", "/api/runs"): (None, list[api.RunSummary], 200),
    ("GET", "/api/runs/{id}"): (None, api.RunDetail, 200),
    ("GET", "/api/runs/{id}/network"): (None, list[api.RunNetworkHost], 200),
    ("GET", "/api/events"): (None, None, 200),
    ("GET", "/api/tasks/{id}"): (None, models.Task, 200),
    ("GET", "/api/usage"): (None, models.UsageSummary, 200),
    ("GET", "/api/sources/job-boards"): (None, list[api.JobBoard], 200),
    ("GET", "/api/sources"): (None, list[api.Source], 200),
    ("PATCH", "/api/sources"): (api.SourcePatch, api.SourcePatchResult, 200),
    ("POST", "/api/sources/custom"): (api.SourceCustom, api.Source, 201),
    ("POST", "/api/sources/add-url"): (api.AddSourceUrl, models.TaskRef, 202),
    ("GET", "/api/sources/health"): (None, list[api.SourceHealth], 200),
    ("GET", "/api/integrations/{name}"): (None, api.IntegrationInfo, 200),
    ("PUT", "/api/integrations/{name}"): (api.IntegrationConfig, api.IntegrationInfo, 200),
    ("GET", "/api/oauth/gmail/start"): (None, None, 307),
    ("GET", "/api/oauth/gmail/callback"): (None, None, 303),
    ("POST", "/api/import/eml"): (Multipart((("files", True),)), api.ImportResult, 200),
    ("POST", "/api/import/csv"): (Multipart((("file", False),)), api.ImportResult, 200),
    ("POST", "/api/paste"): (api.PasteRequest, api.PasteAccepted, 202),
    ("POST", "/api/ingest-tokens"): (api.IngestTokenCreate, api.IngestTokenCreated, 201),
    ("GET", "/api/ingest-tokens"): (None, list[api.IngestTokenInfo], 200),
    ("DELETE", "/api/ingest-tokens/{id}"): (None, None, 204),
    ("POST", "/api/ingest/v1/postings"): (models.IngestPosting, models.IngestResponse, 201),
    ("POST", "/api/ingest/v1/events"): (models.IngestEvent, None, 202),
    ("GET", "/api/ingest/v1/status"): (None, api.IngestStatus, 200),
    ("POST", "/api/apollo/search"): (api.ApolloSearchRequest, api.ApolloSearchResult, 200),
    ("POST", "/api/apollo/reveal"): (api.ApolloRevealRequest, api.Contact, 201),
}

# POST endpoints that take no body: the action is the whole request.
NO_BODY: frozenset[tuple[str, str]] = frozenset({
    ("POST", "/api/export"),
    ("POST", "/api/wizard/test-ai"),
    ("POST", "/api/wizard/test-apollo"),
    ("POST", "/api/facts/confirm-all"),
    ("POST", "/api/jobs/{id}/reviewed"),
})


class EventStream(Response):
    media_type = "text/event-stream"


class Attachment(Response):
    media_type = "application/octet-stream"


# Endpoints whose success response is not a JSON model -> (kind, extra OpenAPI response description).
RAW_RESPONSES: dict[tuple[str, str], tuple[str, dict[int | str, dict[str, Any]]]] = {
    ("GET", "/api/events"): ("sse", {200: {"model": api.SseFrame, "description": "text/event-stream of SseFrame"}}),
    ("GET", "/api/documents/{id}/download"): ("download", {200: {
        "description": "The file as an attachment (Content-Disposition: attachment, X-Content-Type-Options: nosniff)",
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }}),
    ("GET", "/api/oauth/gmail/start"): ("redirect", {307: {"description": "Redirect to the Google consent page"}}),
    ("GET", "/api/oauth/gmail/callback"): ("redirect", {303: {"description": "Redirect back to the Settings screen"}}),
    ("POST", "/api/ingest/v1/events"): ("empty", {202: {"description": "Accepted; no body"}}),
    ("POST", "/api/session"): ("empty", {
        204: {
            "description": "Logged in: Set-Cookie jhp_access (HttpOnly, SameSite=Strict, Path=/)",
            "headers": {"Set-Cookie": {"description": "jhp_access=<token>; HttpOnly; SameSite=Strict; Path=/",
                                       "schema": {"type": "string"}}},
        },
        401: {"description": "Wrong access token"},
    }),
}
RESPONSE_CLASSES: dict[str, type[Response]] = {
    "sse": EventStream, "download": Attachment, "redirect": RedirectResponse, "empty": Response,
}

# Operation descriptions that carry a rule an implementer or a client must not miss.
NOTES: dict[tuple[str, str], str] = {
    ("GET", "/api/ingest/v1/status"): (
        "Guard rule: authenticated by the ingest bearer token through an EXACT-path rule (WP1 guard + WP9), never a "
        "`/api/ingest/v1/` prefix match: a new route under that prefix does not inherit the exemption. No Origin/CORS "
        "surface; answers 401/403 like the other ingest routes."),
    ("GET", "/api/jobs/{id}/evaluation"): (
        "Every text field in the response (evidence and requirement quotes, `jd_quote`, posting fields, rationales, "
        "strengths, gaps) is UNTRUSTED data derived from a posting: render it as plain text only, never as HTML, "
        "markdown or a link, and never feed it back to a model outside `untrusted_text`. 404 when the job has no "
        "evaluation."),
}
INGEST_STATUS_PATH = "/api/ingest/v1/status"
SESSION_PATH = "/api/session"
INGEST_PREFIX = "/api/ingest/v1/"
OAUTH_CALLBACK_PATH = "/api/oauth/gmail/callback"
PUBLIC_PATHS = frozenset({"/healthz"})

# Authentication (WP1 guards): every /api route takes the access token as the X-Access-Token header or the HttpOnly
# jhp_access cookie, except POST /api/session (it creates the cookie), the Gmail OAuth callback (authenticated by its
# single-use server-stored `state`) and /api/ingest/v1/* (ingest bearer token). /healthz is open.
SECURITY_SCHEMES: dict[str, dict[str, Any]] = {
    "AccessToken": {"type": "apiKey", "in": "header", "name": "X-Access-Token",
                    "description": "The access token from the one-time login link (`#access=` fragment)."},
    "AccessCookie": {"type": "apiKey", "in": "cookie", "name": "jhp_access",
                     "description": "Set by POST /api/session: HttpOnly, SameSite=Strict, Path=/."},
    "IngestBearer": {"type": "http", "scheme": "bearer",
                     "description": "App-issued ingest token (`jhp_it_...`), shown once by POST /api/ingest-tokens."},
}
ACCESS_SECURITY: list[dict[str, list[str]]] = [{"AccessToken": []}, {"AccessCookie": []}]


def _security(endpoint: Endpoint) -> list[dict[str, list[str]]]:
    if endpoint.path.startswith(INGEST_PREFIX):
        return [{"IngestBearer": []}]
    if endpoint.path in PUBLIC_PATHS or endpoint.path == OAUTH_CALLBACK_PATH or (
            endpoint.method == "POST" and endpoint.path == SESSION_PATH):
        return []
    return ACCESS_SECURITY


INGEST_STATUS_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing, unknown, expired or revoked ingest token"},
    403: {"description": "Foreign Origin or Host, or an Origin that does not match the token's client"},
    429: {"model": models.RetryAfter, "description": "Rate limited (shares the token's 30/min budget)"},
}

INGEST_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing, unknown, expired or revoked ingest token"},
    403: {"description": "Foreign Origin or Host, or an Origin that does not match the token's client"},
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


def _query(name: str, annotation: Any, default: Any = None) -> inspect.Parameter:
    return inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, annotation=annotation, default=default)


QUERY_PARAMETERS: dict[tuple[str, str], list[inspect.Parameter]] = {
    ("GET", "/api/jobs"): [
        _query("status", Annotated[models.JobStatus | None, Query()]),
        _query("min_score", Annotated[float | None, Query(ge=0, le=5)]),
        _query("q", Annotated[str | None, Query(max_length=200)]),
        _query("source", Annotated[str | None, Query(max_length=80)]),
        _query("page", Annotated[int, Query(ge=1)], 1),
        _query("limit", Annotated[int, Query(ge=1, le=api.MAX_PAGE_LIMIT)], 50),
    ],
    ("GET", "/api/network-log"): [
        _query("limit", Annotated[int, Query(ge=1, le=1000)], 200),
        _query("before", Annotated[datetime | None, Query()]),
        _query("outside_runs", Annotated[bool, Query()], False),
    ],
    ("GET", "/api/runs"): [
        _query("page", Annotated[int, Query(ge=1)], 1),
        _query("limit", Annotated[int, Query(ge=1, le=api.MAX_PAGE_LIMIT)], 20),
    ],
    ("GET", "/api/cv/decisions"): [
        _query("job_id", Annotated[models.JobId, Query()], inspect.Parameter.empty),
    ],
    # OAuth loopback callback: `state` is required and must match the value bound to the start request.
    ("GET", "/api/oauth/gmail/callback"): [
        _query("state", Annotated[str, Query(min_length=16, max_length=200)], inspect.Parameter.empty),
        _query("code", Annotated[str | None, Query(max_length=2000)]),
        _query("error", Annotated[str | None, Query(max_length=200)]),
    ],
}


def _body_parameters(body_model: Any) -> list[inspect.Parameter]:
    kw = inspect.Parameter.KEYWORD_ONLY
    if body_model is None:
        return []
    if isinstance(body_model, Multipart):
        return [
            inspect.Parameter(name, kw, annotation=Annotated[list[UploadFile] if many else UploadFile, File()])
            for name, many in body_model.fields
        ]
    return [inspect.Parameter("body", kw, annotation=Annotated[body_model, Body()])]


def _handler(endpoint: Endpoint, body_model: Any) -> Any:
    async def not_implemented(**_: Any) -> JSONResponse:
        return JSONResponse({"detail": "not implemented"}, status_code=501)

    key = (endpoint.method, endpoint.path)
    params = [*_path_parameters(endpoint), *QUERY_PARAMETERS.get(key, []), *_body_parameters(body_model)]
    params.sort(key=lambda p: p.default is not inspect.Parameter.empty)  # required first, as Python demands
    not_implemented.__signature__ = inspect.Signature(params)  # read by FastAPI's dependency resolver
    return not_implemented


def _operation_id(endpoint: Endpoint) -> str:
    slug = endpoint.path.strip("/").replace("{", "").replace("}", "").replace("/", "_").replace("-", "_")
    return f"{endpoint.method.lower()}_{slug}"


def create_stub_app() -> FastAPI:
    app = FastAPI(title="jhp local API (contract stub)", version=CONTRACT_VERSION, docs_url=None, redoc_url=None)
    for endpoint in ENDPOINTS:
        key = (endpoint.method, endpoint.path)
        body_model, response_model, status = MODELS[key]
        responses: dict[int | str, dict[str, Any]] = {501: {"description": "Not implemented in the contract stub"}}
        if endpoint.path == INGEST_STATUS_PATH:
            responses.update(INGEST_STATUS_ERRORS)
        elif endpoint.path.startswith("/api/ingest/v1/"):
            responses.update(INGEST_ERRORS)
        kind, raw = RAW_RESPONSES.get(key, ("json", {}))
        responses.update(raw)
        app.add_api_route(
            endpoint.path,
            _handler(endpoint, body_model),
            methods=[endpoint.method],
            response_model=response_model,
            response_class=RESPONSE_CLASSES.get(kind, JSONResponse),
            status_code=status,
            summary=endpoint.summary,
            description=NOTES.get(key),
            tags=[endpoint.owner],
            operation_id=_operation_id(endpoint),
            responses=responses,
            openapi_extra={"security": _security(endpoint), **({"x-planned": True} if endpoint.planned else {})},
        )
    return app


def build_openapi() -> dict[str, Any]:
    spec = create_stub_app().openapi()
    components = spec.setdefault("components", {})
    components["securitySchemes"] = SECURITY_SCHEMES
    components.setdefault("schemas", {}).update(_extra_schemas())
    spec["x-task-results"] = {"export": {"$ref": "#/components/schemas/ExportResult"}}
    return spec


def _extra_schemas() -> dict[str, Any]:
    """Schemas no route references: the documented `Task.result` shapes (see `x-task-results`)."""
    schema = api.ExportResult.model_json_schema(ref_template="#/components/schemas/{model}")
    return {"ExportResult": schema}


def render_openapi() -> str:
    return json.dumps(build_openapi(), indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main() -> int:
    OPENAPI_JSON.write_text(render_openapi(), encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {OPENAPI_JSON.name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
