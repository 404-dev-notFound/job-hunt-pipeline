import pytest
from fastapi.testclient import TestClient

from jhp.api.app import create_app
from jhp.api.guards import CSP
from tests.api_core.conftest import BASE, EXTENSION_ID, make_env


BEARER = {"Authorization": "Bearer jhp_it_" + "A" * 43}


def test_healthz_needs_no_token_but_needs_the_right_host(env):
    assert env.bare.get("/healthz").status_code == 200
    for host in ("evil.example", "127.0.0.1:9999", "127.0.0.1", "localhost:8765.evil.example", ""):
        response = env.bare.get("/healthz", headers={"Host": host})
        assert response.status_code == 403, host


def test_bad_host_403_on_data_routes_even_with_token(env):
    response = env.client.get("/api/jobs", headers={"Host": "evil.example"})
    assert response.status_code == 403


def test_both_allowed_hosts_work(env):
    for host in ("127.0.0.1:8765", "localhost:8765", "LOCALHOST:8765"):
        assert env.bare.get("/healthz", headers={"Host": host}).status_code == 200


def test_duplicate_host_header_refused(env):
    response = env.bare.get("/healthz", headers=[("Host", "127.0.0.1:8765"), ("Host", "evil.example")])
    assert response.status_code == 403


def test_missing_token_401_on_every_data_route(env):
    for path in ("/api/jobs", "/api/settings", "/api/secrets", "/api/network-log", "/api/time", "/api/version",
                 "/api/jobs/J-0001", "/api/documents/1/download", "/api/anything-else"):
        assert env.bare.get(path).status_code == 401, path


def test_wrong_token_401_and_cookie_token_accepted(env):
    assert env.bare.get("/api/jobs", headers={"X-Access-Token": "jhp_at_" + "x" * 43}).status_code == 401
    assert env.bare.get("/api/jobs", headers={"Cookie": "jhp_access=nope"}).status_code == 401
    assert env.bare.get("/api/jobs", headers={"Cookie": f"jhp_access={env.token}"}).status_code == 200
    assert env.bare.get("/api/jobs", headers={"X-Access-Token": env.token}).status_code == 200


def test_cross_site_post_403(env):
    headers = {"X-App": "1", "X-Access-Token": env.token, "Content-Type": "application/json"}
    for origin in ("https://evil.example", "http://127.0.0.1:9999", "null", "chrome-extension://" + EXTENSION_ID):
        response = env.bare.put("/api/settings", json={}, headers={**headers, "Origin": origin})
        assert response.status_code == 403, origin
    assert env.bare.put("/api/settings", json={}, headers=headers).status_code == 403  # no Origin at all


def test_missing_x_app_403(env):
    headers = {"Origin": BASE, "X-Access-Token": env.token, "Content-Type": "application/json"}
    assert env.bare.put("/api/settings", json={}, headers=headers).status_code == 403
    assert env.bare.put("/api/settings", json={}, headers={**headers, "X-App": "0"}).status_code == 403


def test_form_content_type_refused_when_body_present(env):
    response = env.client.post("/api/delete-everything", content=b"confirm=DELETE", headers={"Content-Type": "text/plain"})
    assert response.status_code == 415


def test_unsafe_check_runs_before_token_check_and_both_fail_closed(env):
    assert env.bare.delete("/api/secrets/apollo").status_code == 403
    headers = {"X-App": "1", "Origin": BASE}
    assert env.bare.delete("/api/secrets/apollo", headers=headers).status_code == 401


def test_options_preflight_gets_no_cors_headers(env):
    response = env.bare.options("/api/settings", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "PUT"})
    assert not any(k.lower().startswith("access-control-") for k in response.headers)
    assert response.status_code in (401, 405)


def test_no_cors_headers_and_security_headers_on_every_response(env):
    for response in (env.client.get("/api/jobs"), env.bare.get("/api/jobs"), env.bare.get("/healthz"),
                     env.bare.get("/healthz", headers={"Host": "evil.example"}), env.client.get("/api/jobs/J-0404")):
        assert not any(k.lower().startswith("access-control-") for k in response.headers)
        assert response.headers["content-security-policy"] == CSP
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in CSP and "connect-src 'self'" in CSP and "default-src 'self'" in CSP
    assert env.client.get("/api/jobs").headers["cache-control"] == "no-store"


def test_csp_header(env):
    assert env.bare.get("/healthz").headers["content-security-policy"].startswith("default-src 'self'")


def test_docs_and_openapi_not_served(env):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert env.client.get(path).status_code in (401, 404)
        assert env.bare.get(path).status_code == 404


def test_json_body_cap_413(env):
    big = b'{"ui": {"x": "' + b"a" * (1024 * 1024 + 10) + b'"}}'
    assert env.client.put("/api/settings", content=big).status_code == 413


def test_streamed_body_cap_413_without_content_length(env):
    def chunks():
        for _ in range(20):
            yield b"a" * 100_000
    response = env.client.put("/api/settings", content=chunks(), headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_websocket_refused(env):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with env.bare.websocket_connect("/api/events"):
            pass


# ---- ingest routes: own origin rules, no access token, no X-App

@pytest.fixture
def ingest_app(tmp_path):
    from fastapi import APIRouter

    def build(extension_id):
        config, app = make_env(tmp_path / extension_id[:3] if extension_id else tmp_path / "none", extension_id)
        probe = APIRouter()

        @probe.post("/api/ingest/v1/postings")
        def ingest(body: dict):
            return {"ok": True}

        app.include_router(probe)
        return app
    return build


def test_ingest_origin_rules(ingest_app):
    app = ingest_app(EXTENSION_ID)
    with TestClient(app, base_url=BASE) as client:
        client.headers.update(BEARER)
        json_headers = {"Content-Type": "application/json"}
        ok = client.post("/api/ingest/v1/postings", json={"a": 1})  # no Origin: contrib CLI
        assert ok.status_code == 200 and "access-control-allow-origin" not in ok.headers
        ext = client.post("/api/ingest/v1/postings", json={"a": 1}, headers={"Origin": "chrome-extension://" + EXTENSION_ID})
        assert ext.status_code == 200
        assert ext.headers["access-control-allow-origin"] == "chrome-extension://" + EXTENSION_ID
        for origin in ("https://evil.example", BASE, "chrome-extension://" + "q" * 32, "null"):
            assert client.post("/api/ingest/v1/postings", json={}, headers={"Origin": origin}).status_code == 403, origin
        assert client.post("/api/ingest/v1/postings", content=b"x=1", headers={"Content-Type": "text/plain"}).status_code == 415
        pre = client.options("/api/ingest/v1/postings", headers={
            "Origin": "chrome-extension://" + EXTENSION_ID, "Access-Control-Request-Method": "POST", **json_headers})
        assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "chrome-extension://" + EXTENSION_ID
        bad_pre = client.options("/api/ingest/v1/postings", headers={"Origin": "https://evil.example"})
        assert bad_pre.status_code == 403 and "access-control-allow-origin" not in bad_pre.headers
        assert client.post("/api/ingest/v1/postings", content=b"{" + b"a" * (512 * 1024 + 1) + b"}",
                           headers=json_headers).status_code == 413
        assert client.post("/api/ingest/v1/postings", json={}, headers={"Host": "evil.example"}).status_code == 403


def test_empty_extension_id_refuses_every_extension_origin(ingest_app):
    app = ingest_app("")
    with TestClient(app, base_url=BASE) as client:
        client.headers.update(BEARER)
        assert client.post("/api/ingest/v1/postings", json={}).status_code == 200
        for origin in ("chrome-extension://" + EXTENSION_ID, "chrome-extension://", "chrome-extension://undefined"):
            assert client.post("/api/ingest/v1/postings", json={}, headers={"Origin": origin}).status_code == 403
        assert client.options("/api/ingest/v1/postings", headers={"Origin": "chrome-extension://" + EXTENSION_ID}).status_code == 403


def test_app_refuses_data_routes_before_lifespan_started(tmp_path):
    config, app = make_env(tmp_path)
    client = TestClient(create_app(config), base_url=BASE)  # lifespan not entered: no token exists
    assert client.get("/api/jobs", headers={"X-Access-Token": "anything-at-all-123"}).status_code == 401


@pytest.mark.parametrize("path", ["/API/jobs", "/Api/settings", "/api", "///api/secrets"])
def test_no_spelling_of_an_api_path_dodges_the_token(env, path):
    assert env.bare.get(path).status_code == 401


# ---- every registered route, including non-/api and SPA-style fallbacks

def _all_routes(extra_routers=()):
    from jhp.api.app import discover_routers
    seen = []
    for router in [*discover_routers(), *extra_routers]:
        for route in router.routes:
            for method in sorted(route.methods - {"HEAD"}):
                seen.append((method, route.path))
    return seen


def _concrete(path):
    import re
    path = path.replace("{name}", "apollo").replace("{id}", "J-0001")
    return re.sub(r"\{[^}]*:path\}", "some/deep/file.js", re.sub(r"\{[^}:]*\}", "1", path))


@pytest.fixture
def spa_env(tmp_path):
    """The real app plus a static-UI style shell and catch-all, as WP11 will mount them."""
    from fastapi import APIRouter
    config, app = make_env(tmp_path)
    shell = APIRouter()

    @shell.get("/")
    def index():
        return {"shell": True}

    @shell.get("/assets/{rest:path}")
    def assets(rest: str):
        return {"asset": rest}

    @shell.get("/{spa:path}")
    def spa(spa: str):
        return {"spa": spa}

    app.include_router(shell)
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as client:
        yield app, client, [shell]


def test_every_registered_route_enforces_the_host_guard(spa_env):
    app, client, extra = spa_env
    routes = _all_routes(extra)
    assert len(routes) >= 20 and ("GET", "/{spa:path}") in routes
    headers = {"X-App": "1", "Origin": BASE, "X-Access-Token": app.state.access_token, "Content-Type": "application/json"}
    for method, path in routes:
        for host in ("evil.example", "127.0.0.1:1", "localhost"):
            response = client.request(method, _concrete(path), headers={**headers, "Host": host}, content=b"{}")
            assert response.status_code == 403, (method, path, host, response.status_code)


def test_every_api_route_demands_the_access_token_and_every_unsafe_route_the_csrf_headers(spa_env):
    app, client, extra = spa_env
    for method, path in _all_routes(extra):
        url = _concrete(path)
        # ingest authenticates by bearer token and the OAuth callback by its single-use state (tests below)
        if not url.startswith("/api/") or url.startswith("/api/ingest/v1/") or (method, path) in (
                ("POST", "/api/session"), ("GET", "/api/oauth/gmail/callback")):
            continue
        no_token = client.request(method, url, headers={"X-App": "1", "Origin": BASE, "Content-Type": "application/json"},
                                  content=b"{}" if method != "GET" else None)
        assert no_token.status_code == 401, (method, path)
        if method not in ("GET", "HEAD", "OPTIONS"):
            no_csrf = client.request(method, url, headers={"X-Access-Token": app.state.access_token,
                                                           "Content-Type": "application/json"}, content=b"{}")
            assert no_csrf.status_code == 403, (method, path)


def test_shell_routes_outside_api_stay_public_but_get_security_headers(spa_env):
    _, client, _ = spa_env
    for path in ("/", "/assets/app.js", "/some/spa/route"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["content-security-policy"].startswith("default-src 'self'")


# ---- WP9 needs: extension ingest (bearer shape, PNA preflight) and the state-authenticated OAuth callback

OTHER_ID = "ponmlkjihgfedcbaponmlkjihgfedcba"


def test_ingest_requires_a_bearer_shaped_token_before_the_route_runs(ingest_app):
    with TestClient(ingest_app(EXTENSION_ID), base_url=BASE) as client:
        body = {"Content-Type": "application/json"}
        for auth in (None, "Basic abc", "Bearer short", "Bearer jhp_at_" + "A" * 43, "bearer jhp_it_" + "A" * 43,
                     "Bearer jhp_it_" + "A" * 42, "Bearer jhp_it_" + "A" * 44):
            headers = {**body, **({"Authorization": auth} if auth else {})}
            assert client.post("/api/ingest/v1/postings", json={}, headers=headers).status_code == 401, auth
        assert client.post("/api/ingest/v1/postings", json={}, headers={**body, **BEARER}).status_code == 200


def test_ingest_never_bypasses_host_body_cap_or_content_type(ingest_app):
    with TestClient(ingest_app(EXTENSION_ID), base_url=BASE) as client:
        origin = {"Origin": "chrome-extension://" + EXTENSION_ID, **BEARER}
        assert client.post("/api/ingest/v1/postings", json={}, headers={**origin, "Host": "evil.example"}).status_code == 403
        assert client.post("/api/ingest/v1/postings", content=b"a=1", headers={**origin, "Content-Type": "text/plain"}).status_code == 415
        assert client.post("/api/ingest/v1/postings", content=b"{" + b"a" * (512 * 1024 + 1) + b"}",
                           headers={**origin, "Content-Type": "application/json"}).status_code == 413


@pytest.mark.parametrize("origin", ["null", "chrome-extension://" + OTHER_ID, "https://evil.example", BASE, "chrome-extension://",
                                    "CHROME-EXTENSION://" + EXTENSION_ID, "chrome-extension://" + EXTENSION_ID + "/"])
def test_ingest_rejects_every_origin_except_the_exact_extension_origin(ingest_app, origin):
    with TestClient(ingest_app(EXTENSION_ID), base_url=BASE) as client:
        response = client.post("/api/ingest/v1/postings", json={}, headers={"Origin": origin, **BEARER})
        assert response.status_code == 403 and "access-control-allow-origin" not in response.headers
        pre = client.options("/api/ingest/v1/postings", headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                                                  "Access-Control-Request-Private-Network": "true"})
        assert pre.status_code == 403
        assert not any(k.lower().startswith("access-control-") for k in pre.headers)


def test_preflight_grants_private_network_access_only_when_asked_and_only_to_the_extension(ingest_app):
    with TestClient(ingest_app(EXTENSION_ID), base_url=BASE) as client:
        origin = "chrome-extension://" + EXTENSION_ID
        asked = client.options("/api/ingest/v1/postings", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Private-Network": "true"})
        assert asked.status_code == 204
        assert asked.headers["access-control-allow-private-network"] == "true"
        assert asked.headers["access-control-allow-origin"] == origin and asked.headers["access-control-allow-methods"] == "POST"
        plain = client.options("/api/ingest/v1/postings", headers={"Origin": origin, "Access-Control-Request-Method": "POST"})
        assert "access-control-allow-private-network" not in plain.headers
        real = client.post("/api/ingest/v1/postings", json={}, headers={"Origin": origin, **BEARER})
        assert real.headers["access-control-allow-origin"] == origin
        assert "access-control-allow-methods" not in real.headers and "access-control-allow-private-network" not in real.headers


def test_extension_origin_does_not_unlock_any_other_path(env):
    ext = {"Origin": "chrome-extension://" + EXTENSION_ID, "X-Access-Token": env.token, "Content-Type": "application/json"}
    for method, path in (("PUT", "/api/settings"), ("POST", "/api/export"), ("DELETE", "/api/secrets/apollo"),
                         ("POST", "/api/delete-everything"), ("POST", "/api/ingest-tokens")):
        response = env.bare.request(method, path, headers={**ext, "X-App": "1"}, content=b"{}")
        assert response.status_code == 403, path
    assert env.bare.get("/api/jobs", headers={"Origin": ext["Origin"]}).status_code == 401
    pre = env.bare.options("/api/settings", headers={"Origin": ext["Origin"], "Access-Control-Request-Method": "PUT"})
    assert not any(k.lower().startswith("access-control-") for k in pre.headers)


CALLBACK = "/api/oauth/gmail/callback"
STATE = "a" * 32


def test_oauth_callback_skips_only_the_token_and_validates_its_query(env):
    ok = env.bare.get(f"{CALLBACK}?state={STATE}&code=4%2F0AbCd-ef_gh&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fgmail.readonly"
                      "&authuser=0&prompt=consent&iss=https%3A%2F%2Faccounts.google.com")
    assert ok.status_code == 404  # passed the guard; no route yet (WP9 adds it)
    assert env.bare.get(f"{CALLBACK}?state={STATE}&error=access_denied").status_code == 404


@pytest.mark.parametrize("query", [
    "", "state=short", f"state={STATE}&state={STATE}", f"state={STATE}&evil=1", f"state={STATE}&code=", "code=abc",
    f"state={STATE}&code=" + "a" * 2001, f"state={STATE}&code=a<b>", f"state={'a' * 201}", f"state={STATE};x",
    f"state={STATE}&iss=https%3A%2F%2Fevil.example", f"state={STATE}&authuser=1234", "state=" + "%00" * 20, "&&",
    f"state={STATE}&error=" + "x" * 201,
])
def test_oauth_callback_rejects_a_sloppy_query(env, query):
    assert env.bare.get(f"{CALLBACK}?{query}").status_code == 400


def test_oauth_callback_exemption_is_one_get_path_only(env):
    assert env.bare.get("/api/oauth/gmail/start").status_code == 401
    assert env.bare.get(f"{CALLBACK}/extra?state={STATE}").status_code == 401
    assert env.bare.get(f"/api/oauth/gmail/callbackx?state={STATE}").status_code == 401
    assert env.bare.post(f"{CALLBACK}?state={STATE}", headers={"X-App": "1", "Origin": BASE}).status_code == 401
    assert env.bare.post(f"{CALLBACK}?state={STATE}").status_code == 403
    assert env.bare.get(f"{CALLBACK}?state={STATE}", headers={"Host": "evil.example"}).status_code == 403
    assert env.bare.get("/api/jobs?state=" + STATE).status_code == 401


@pytest.mark.parametrize("name", ["gmail_oauth", "gmail_state", "ingest_token_meta", "wall_state", "apollo_state", "other", "gmail_oauth/x"])
def test_internal_integration_rows_are_not_addressable_through_the_generic_endpoints(env, name):
    for method in ("GET", "PUT", "DELETE", "PATCH"):
        response = env.client.request(method, f"/api/integrations/{name}", json={"name": "gmail", "enabled": True}
                                      if method in ("PUT", "PATCH") else None)
        assert response.status_code == 404, (method, name)
    assert env.bare.get(f"/api/integrations/{name}").status_code == 401  # and the token still comes first


def test_public_integration_names_pass_the_guard(env):
    for name in ("alerts", "gmail", "apollo", "tiers"):
        assert env.client.get(f"/api/integrations/{name}").status_code in (200, 404, 405)  # routed by WP9, not blocked by WP1
