"""Contract tests for the HTTP endpoint list (A8), env/secret registry (A1) and contract hygiene."""
import json
import re
from pathlib import Path
from typing import get_args

import pydantic
import pytest
from fastapi.testclient import TestClient

from contracts import api_models, api_stub, endpoints, env, models
from contracts.fixtures import FIXTURE_MODELS, load_fixture, load_fixture_json

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
OPENAPI_JSON = CONTRACTS_DIR / "openapi.json"
METHODS = {"GET", "PUT", "POST", "PATCH", "DELETE"}


def test_endpoint_markdown_matches_python_list():
    assert endpoints.parse_markdown((CONTRACTS_DIR / "openapi-endpoints.md").read_text(encoding="utf-8")) == list(
        endpoints.ENDPOINTS
    )


def test_endpoints_are_unique_and_well_formed():
    keys = [(e.method, e.path) for e in endpoints.ENDPOINTS]
    assert len(keys) == len(set(keys))
    for e in endpoints.ENDPOINTS:
        assert e.method in METHODS
        assert e.path == "/healthz" or e.path.startswith("/api/")
        assert re.fullmatch(r"WP\d+", e.owner)


def test_every_endpoint_exists_in_generated_openapi():
    spec = api_stub.build_openapi()
    for e in endpoints.ENDPOINTS:
        assert e.path in spec["paths"], f"{e.path} missing from OpenAPI"
        assert e.method.lower() in spec["paths"][e.path], f"{e.method} {e.path} missing from OpenAPI"


def test_openapi_has_no_endpoint_outside_the_list():
    spec = api_stub.build_openapi()
    listed = {(e.method.lower(), e.path) for e in endpoints.ENDPOINTS}
    generated = {(m, p) for p, ops in spec["paths"].items() for m in ops}
    assert generated == listed


def test_committed_openapi_json_is_current():
    committed = json.loads(OPENAPI_JSON.read_text(encoding="utf-8"))
    assert committed == api_stub.build_openapi(), "openapi.json is stale: run python -m contracts.api_stub"
    assert OPENAPI_JSON.read_text(encoding="utf-8") == api_stub.render_openapi()


def test_stub_routes_answer_501():
    client = TestClient(api_stub.create_stub_app())
    assert client.get("/healthz").status_code == 501
    assert client.get("/api/jobs/J-0001").status_code == 501


def test_ingest_endpoint_declares_its_contract_models():
    spec = api_stub.build_openapi()
    op = spec["paths"]["/api/ingest/v1/postings"]["post"]
    ref = op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/IngestPosting")
    assert "IngestResponse" in json.dumps(op["responses"])


def test_secret_name_path_is_constrained_to_registry():
    spec = api_stub.build_openapi()
    params = spec["paths"]["/api/secrets/{name}"]["put"]["parameters"]
    schema = json.dumps(params)
    for name in models.USER_SECRET_NAMES:
        assert name in schema
    for name in models.INTERNAL_SECRET_NAMES:  # internal rows are never reachable through the secrets API
        assert name not in schema


def test_every_env_var_is_documented_both_ways():
    text = (CONTRACTS_DIR / "env.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"`(JHP_[A-Z_]+)`", text))
    assert documented == set(env.ENV_VARS)


def test_every_secret_name_is_documented():
    text = (CONTRACTS_DIR / "env.md").read_text(encoding="utf-8")
    for name in models.SECRET_NAMES:
        assert f"`{name}`" in text


def test_env_defaults_are_consistent():
    assert env.ENV_VARS["JHP_PUBLIC_ORIGIN"].default == "http://127.0.0.1:8765"
    assert env.ENV_VARS["JHP_MASTER_KEY_FILE"].default.startswith(env.ENV_VARS["JHP_SECRETS_DIR"].default)
    assert env.ENV_VARS["JHP_SCANNER_TOKEN_FILE"].default.startswith(env.ENV_VARS["JHP_SECRETS_DIR"].default)
    for var in env.ENV_VARS.values():
        assert var.used_by and set(var.used_by) <= env.SERVICES
        assert not var.secret_value, "env vars may point at secret files, never hold secret values"


def test_crypto_parameters():
    assert env.SECRETS_HKDF_INFO == b"jhp/secrets/v1"
    assert env.secrets_aad("ai:anthropic", 1) == b"secrets|ai:anthropic|v1"
    with pytest.raises(ValueError):
        env.secrets_aad("not-a-secret", 1)


FORBIDDEN_WORDS = re.compile(r"\b(TODO|FIXME|TBD|XXX|HACK|placeholder|lorem ipsum)\b", re.IGNORECASE)


def test_no_contract_file_contains_a_placeholder():
    offenders = []
    for path in sorted(CONTRACTS_DIR.rglob("*")):
        if path.is_file() and path.suffix in {".py", ".sql", ".md", ".json", ".ndjson"}:
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if FORBIDDEN_WORDS.search(line):
                    offenders.append(f"{path.name}:{number}")
    assert offenders == []


def test_contract_fixtures_use_reserved_example_domains_only():
    urls = []
    for path in (CONTRACTS_DIR / "fixtures").glob("*json"):
        urls += re.findall(r"https?://([^/\"\s]+)", path.read_text(encoding="utf-8"))
    assert urls
    for host in urls:
        assert host.endswith(("example.com", "example.org", "example.net")), host


def test_every_endpoint_has_a_models_row():
    assert set(api_stub.MODELS) == {(e.method, e.path) for e in endpoints.ENDPOINTS}


def test_every_endpoint_is_typed_or_explicitly_allow_listed():
    for e in endpoints.ENDPOINTS:
        key = (e.method, e.path)
        body, response, status = api_stub.MODELS[key]
        if e.method == "DELETE":
            assert body is None and response is None and status == 204, key
            continue
        if e.method in {"POST", "PUT", "PATCH"} and key not in api_stub.NO_BODY:
            assert body is not None, f"{key} has no request body model"
        if key in api_stub.NO_BODY:
            assert body is None, key
        if key in api_stub.RAW_RESPONSES:
            assert response is None, key
        else:
            assert response is not None, f"{key} has no response model and is not on RAW_RESPONSES"
    assert {kind for kind, _ in api_stub.RAW_RESPONSES.values()} <= {"sse", "download", "redirect", "empty"}


def test_openapi_declares_request_bodies_and_success_schemas():
    spec = api_stub.build_openapi()
    for e in endpoints.ENDPOINTS:
        op = spec["paths"][e.path][e.method.lower()]
        key = (e.method, e.path)
        if e.method in {"POST", "PUT", "PATCH"} and key not in api_stub.NO_BODY:
            assert "requestBody" in op, f"{key} has no requestBody in openapi.json"
        if e.method != "DELETE" and api_stub.RAW_RESPONSES.get(key, ("json",))[0] in {"json", "sse"}:
            status = str(api_stub.MODELS[key][2])
            content = op["responses"][status]["content"]
            assert any("schema" in media and media["schema"] for media in content.values()), key


def test_wizard_put_and_multipart_uploads_have_bodies():
    spec = api_stub.build_openapi()
    wizard = spec["paths"]["/api/wizard"]["put"]["requestBody"]["content"]["application/json"]["schema"]
    assert wizard["$ref"].endswith("/WizardState")
    for path in ("/api/cv/upload", "/api/import/eml", "/api/import/csv"):
        assert "multipart/form-data" in spec["paths"][path]["post"]["requestBody"]["content"], path


def test_oauth_callback_requires_state():
    spec = api_stub.build_openapi()
    params = {p["name"]: p for p in spec["paths"]["/api/oauth/gmail/callback"]["get"]["parameters"]}
    assert params["state"]["required"] is True


def test_sse_frame_is_declared_as_event_stream():
    spec = api_stub.build_openapi()
    content = spec["paths"]["/api/events"]["get"]["responses"]["200"]["content"]
    assert content["text/event-stream"]["schema"]["$ref"].endswith("/SseFrame")


def _model_classes(annotation):
    args = get_args(annotation)
    if isinstance(annotation, type) and issubclass(annotation, pydantic.BaseModel):
        return [annotation]
    return [m for a in args for m in _model_classes(a)]


def test_every_api_model_has_a_fixture_for_the_frontend_mocks():
    covered = set(FIXTURE_MODELS.values()) | {api_models.SessionLogin}  # SessionLogin holds a secret: tested directly
    missing = set()
    for body, response, _ in api_stub.MODELS.values():
        for annotation in (body, response):
            if annotation is None or isinstance(annotation, api_stub.Multipart):
                continue
            missing |= {m.__name__ for m in _model_classes(annotation) if m not in covered}
    assert missing == set()


@pytest.mark.parametrize(
    "model, server_owned",
    [
        (models.SettingsUpdate, {"ack_at", "wizard"}),
        (models.AiSettingsUpdate, {"status"}),
        (models.ProfileUpdate, {"version", "base_cv_document_id"}),
        (models.FactPatch, {"id", "kind", "source_document_id", "source_quote", "provenance", "confirmed_at",
                            "supersedes", "ord"}),
    ],
)
def test_update_bodies_cannot_set_server_owned_fields(model, server_owned):
    assert not server_owned & set(model.model_fields)


def test_settings_put_body_rejects_ai_status():
    raw = load_fixture_json("settings_update.json")
    raw["ai"]["status"] = "ok"
    with pytest.raises(pydantic.ValidationError):
        models.SettingsUpdate.model_validate(raw)


def test_paste_needs_exactly_one_of_text_or_url():
    with pytest.raises(pydantic.ValidationError, match="exactly one"):
        api_models.PasteRequest(text=None, url=None)
    with pytest.raises(pydantic.ValidationError, match="exactly one"):
        api_models.PasteRequest(text="Data analyst role", url="https://jobs.example.com/x")
    with pytest.raises(pydantic.ValidationError):
        api_models.PasteRequest(text="<p>hidden</p>")


def test_ingest_token_info_never_carries_the_token_or_hash():
    assert not {"token", "token_sha256"} & set(api_models.IngestTokenInfo.model_fields)
    assert load_fixture("ingest_token_created.json").token.startswith(env.INGEST_TOKEN_PREFIX)
    with pytest.raises(pydantic.ValidationError):
        api_models.IngestTokenCreated.model_validate({**load_fixture_json("ingest_token_created.json"), "token": "abc"})


def test_document_paths_are_relative_and_cannot_escape():
    raw = load_fixture_json("document_create.json")
    for bad in ("/etc/passwd", "../x", "a/../../b", "a//b", "./a", "C:\\x"):
        with pytest.raises(pydantic.ValidationError):
            api_models.DocumentCreate.model_validate({**raw, "path": bad})


def test_integration_body_is_discriminated_by_name():
    adapter = pydantic.TypeAdapter(api_models.IntegrationConfig)
    assert isinstance(adapter.validate_python(load_fixture_json("apollo_config.json")), api_models.ApolloConfig)
    with pytest.raises(pydantic.ValidationError):
        adapter.validate_python({"name": "apollo", "credits_per_run": 11})
    with pytest.raises(pydantic.ValidationError):
        adapter.validate_python({"name": "slack"})


# --------------------------------------------------------------------------- contract follow-up: session, planned, security

PLANNED = {
    ("GET", "/api/jobs/{id}/contacts"), ("GET", "/api/cv/decisions"),
    ("PUT", "/api/cv/decisions"), ("GET", "/api/ingest/v1/status"), ("POST", "/api/apollo/search"),
    ("POST", "/api/apollo/reveal"),
}


def test_planned_endpoints_are_exactly_the_contract_only_ones_and_flagged_in_openapi():
    assert {(e.method, e.path) for e in endpoints.ENDPOINTS if e.planned} == PLANNED
    spec = api_stub.build_openapi()
    for e in endpoints.ENDPOINTS:
        assert spec["paths"][e.path][e.method.lower()].get("x-planned", False) == e.planned, e


def test_session_endpoints_are_documented():
    spec = api_stub.build_openapi()
    login = spec["paths"]["/api/session"]["post"]
    assert login["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/SessionLogin")
    assert {"204", "401"} <= set(login["responses"])
    assert "jhp_access" in json.dumps(login["responses"]["204"])
    assert "HttpOnly" in json.dumps(login["responses"]["204"]) and "SameSite=Strict" in json.dumps(login["responses"]["204"])
    assert "204" in spec["paths"]["/api/session"]["delete"]["responses"]


def test_security_schemes_and_per_operation_requirements():
    spec = api_stub.build_openapi()
    schemes = spec["components"]["securitySchemes"]
    assert schemes["AccessToken"] == {**schemes["AccessToken"], "type": "apiKey", "in": "header", "name": "X-Access-Token"}
    assert (schemes["AccessCookie"]["in"], schemes["AccessCookie"]["name"]) == ("cookie", "jhp_access")
    assert (schemes["IngestBearer"]["type"], schemes["IngestBearer"]["scheme"]) == ("http", "bearer")
    open_routes, ingest_routes = set(), set()
    for e in endpoints.ENDPOINTS:
        security = spec["paths"][e.path][e.method.lower()]["security"]
        if security == []:
            open_routes.add((e.method, e.path))
        elif security == [{"IngestBearer": []}]:
            ingest_routes.add((e.method, e.path))
        else:
            assert security == [{"AccessToken": []}, {"AccessCookie": []}], e
    assert open_routes == {("GET", "/healthz"), ("POST", "/api/session"), ("GET", "/api/oauth/gmail/callback")}
    assert ingest_routes == {(e.method, e.path) for e in endpoints.ENDPOINTS if e.path.startswith("/api/ingest/v1/")}


def test_ingest_status_is_token_authenticated_and_returns_client_and_tiers():
    spec = api_stub.build_openapi()
    op = spec["paths"]["/api/ingest/v1/status"]["get"]
    assert "requestBody" not in op
    assert op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/IngestStatus")
    assert {"401", "403", "429"} <= set(op["responses"])
    status = load_fixture("ingest_status.json")
    assert status.client == "contrib" and status.tiers.t3 and status.accepting


@pytest.mark.parametrize(("client", "tiers", "accepting", "valid"), [
    ("contrib", {"t3": True}, True, True), ("contrib", {"t3": False}, False, True), ("contrib", {"t3": False}, True, False),
    ("contrib", {"t2": True, "t3": False}, True, False),
    ("extension", {"t2": True}, True, True), ("extension", {"t2": False, "t3": True}, True, False),
])
def test_ingest_status_accepting_must_match_the_clients_tier(client, tiers, accepting, valid):
    raw = {"client": client, "tiers": tiers, "accepting": accepting}
    if valid:
        assert api_models.IngestStatus.model_validate(raw)
    else:
        with pytest.raises(pydantic.ValidationError):
            api_models.IngestStatus.model_validate(raw)


def test_export_result_shape_is_published_and_task_results_are_mapped():
    spec = api_stub.build_openapi()
    assert spec["components"]["schemas"]["ExportResult"]["required"] == ["document_id"]
    from jhp.export.service import ExportResult as ProducedResult  # what WP1's handler really returns validates
    produced = ProducedResult(document_id=3, file_name="e.zip", rows={"jobs": 1}, files_included=0, files_skipped=1)
    assert api_models.ExportResult.model_validate(produced.as_task_result()).document_id == 3
    assert spec["x-task-results"]["export"] == {"$ref": "#/components/schemas/ExportResult"}
    assert load_fixture("export_result.json").document_id == 17
    assert api_models.ExportResult.model_validate({"document_id": 1}).rows is None  # only document_id is required
    with pytest.raises(pydantic.ValidationError):
        api_models.ExportResult.model_validate({"file_name": "x.zip"})
    with pytest.raises(pydantic.ValidationError):
        api_models.ExportResult.model_validate({"document_id": 1, "path": "/etc"})


def test_cv_decisions_contract():
    spec = api_stub.build_openapi()
    get = spec["paths"]["/api/cv/decisions"]["get"]
    assert {p["name"]: p["required"] for p in get["parameters"]} == {"job_id": True}
    put = spec["paths"]["/api/cv/decisions"]["put"]
    assert put["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/CvDecisionsUpdate")
    raw = load_fixture_json("cv_decisions_update.json")
    raw["decisions"].append(dict(raw["decisions"][0]))  # same slot twice
    with pytest.raises(pydantic.ValidationError):
        api_models.CvDecisionsUpdate.model_validate(raw)
    for bad in ({"slot_id": "s", "decision": "maybe"}, {"slot_id": "", "decision": "accepted"}):
        with pytest.raises(pydantic.ValidationError):
            api_models.CvDecision.model_validate(bad)
    raw = load_fixture_json("cv_decisions_update.json")
    raw["decisions"] = [{"slot_id": f"s{i}", "decision": "accepted"} for i in range(201)]
    with pytest.raises(pydantic.ValidationError):
        api_models.CvDecisionsUpdate.model_validate(raw)


def test_apollo_reveal_needs_an_explicit_true_confirmation():
    spec = api_stub.build_openapi()
    assert spec["paths"]["/api/apollo/reveal"]["post"]["x-planned"] is True
    for confirm in (False, "true", 1, None):
        raw = {**load_fixture_json("apollo_reveal_request.json"), "confirm": confirm}
        with pytest.raises(pydantic.ValidationError):
            api_models.ApolloRevealRequest.model_validate(raw)
    with pytest.raises(pydantic.ValidationError):  # no confirm field at all
        api_models.ApolloRevealRequest.model_validate({"job_id": "J-0042", "person_id": "ap-1"})


def test_planned_marker_round_trips_through_the_markdown_block():
    block = endpoints.render_markdown_block()
    assert block.count("[planned]") == len(PLANNED)
    parsed = endpoints.parse_markdown(block)
    assert parsed == list(endpoints.ENDPOINTS)


def test_session_login_token_is_secret_and_bounded():
    login = api_models.SessionLogin.model_validate({"token": "x" * 20})
    assert "x" * 20 not in repr(login) and "x" * 20 not in str(login.model_dump())
    for bad in ("short", "x" * 201):
        with pytest.raises(pydantic.ValidationError):
            api_models.SessionLogin.model_validate({"token": bad})


def test_extension_id_default_stays_empty_in_the_contract_and_is_defaulted_by_compose_and_documented():
    """Fail-closed contract default (reviewers); compose and env.md carry the shipped id (tests/test_compose_policy.py)."""
    assert env.ENV_VARS["JHP_EXTENSION_ID"].default == ""
    row = next(line for line in (CONTRACTS_DIR / "env.md").read_text(encoding="utf-8").splitlines()
               if line.startswith("| `JHP_EXTENSION_ID`"))
    assert "empty" in row and "compose.yaml" in row and "hogeicidbjdfgomkbbgefmkfeedfdpdn" in row


def test_operation_notes_carry_the_ingest_status_guard_rule_and_the_untrusted_evaluation_rule():
    spec = api_stub.build_openapi()
    status = spec["paths"]["/api/ingest/v1/status"]["get"]["description"]
    assert "EXACT-path" in status and "prefix" in status and "bearer" in status
    evaluation = spec["paths"]["/api/jobs/{id}/evaluation"]["get"]["description"]
    assert "UNTRUSTED" in evaluation and "plain text" in evaluation and "jd_quote" in evaluation
    assert set(api_stub.NOTES) <= {(e.method, e.path) for e in endpoints.ENDPOINTS}
