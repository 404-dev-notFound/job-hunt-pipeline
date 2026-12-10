"""Contract tests for the HTTP endpoint list (A8), env/secret registry (A1) and contract hygiene."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from contracts import api_stub, endpoints, env, models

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
    for name in models.SECRET_NAMES:
        assert name in schema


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
