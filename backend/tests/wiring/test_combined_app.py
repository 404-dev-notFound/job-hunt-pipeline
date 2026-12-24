"""The REAL app (every shipped router mounted, lifespan running) against the guards, route by route.

The guard tests of each package build their own small app, so a router that is mounted in production but not
in their fixture escapes them. This module enumerates `app.routes` of the app that production runs and checks
Host, Origin/X-App and the access token for every method of every route (the request guards run before routing).
"""
import re

from jhp.api.guards import CSP
from tests.api_core.conftest import BASE

STREAMING = frozenset({"/api/events"})  # SSE: an authorised request never ends
UNSAFE = ("POST", "PUT", "PATCH", "DELETE")
BAD_HOSTS = ("evil.example", "127.0.0.1:1", "localhost", "127.0.0.1:8765.evil.example", "")
BAD_ORIGINS = ("https://evil.example", "null", "http://127.0.0.1:9999", "http://127.0.0.1:8765/")
REQUIRED_ROUTES = {
    ("GET", "/healthz"), ("GET", "/api/jobs"), ("GET", "/api/jobs/{id}"), ("PATCH", "/api/jobs/{id}"),
    ("GET", "/api/settings"), ("PUT", "/api/settings"), ("GET", "/api/secrets"), ("PUT", "/api/secrets/{name}"),
    ("GET", "/api/wizard"), ("PUT", "/api/wizard"), ("POST", "/api/wizard/test-ai"), ("GET", "/api/profile"),
    ("GET", "/api/templates"), ("GET", "/api/usage"), ("GET", "/api/schedule"), ("PUT", "/api/schedule"),
    ("GET", "/api/runs"), ("POST", "/api/runs"), ("GET", "/api/tasks/{task_id}"), ("GET", "/api/events"),
    ("POST", "/api/session"), ("DELETE", "/api/session"), ("GET", "/api/version"),
    ("GET", "/api/sources"), ("PATCH", "/api/sources"), ("POST", "/api/sources/custom"), ("POST", "/api/sources/add-url"),
    ("GET", "/api/sources/health"), ("GET", "/api/jobs/{job_id}/scores"), ("GET", "/api/jobs/{job_id}/evaluation"),
}


def _flatten(routes, prefix=""):
    """FastAPI >= 0.16x keeps include_router() results as lazy `_IncludedRouter` objects: walk them."""
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _flatten(inner.routes, prefix + getattr(route.include_context, "prefix", ""))
        elif hasattr(route, "methods") and hasattr(route, "path"):
            yield route, prefix + route.path


def all_routes(app):
    seen = []
    for route, path in _flatten(app.routes):
        for method in sorted((route.methods or set()) - {"HEAD"}):
            seen.append((method, path))
    return seen


def concrete(path):
    path = path.replace("{name}", "apollo").replace("{id}", "J-0001").replace("{job_id}", "J-0001").replace("{task_id}", "1").replace("{run_id}", "1")
    return re.sub(r"\{[^}]*:path\}", "some/deep/file.js", re.sub(r"\{[^}:]*\}", "1", path))


def creds(app):
    return {"X-App": "1", "Origin": BASE, "X-Access-Token": app.state.access_token, "Content-Type": "application/json"}


def is_special(url):
    """Routes with their own, narrower auth: the session login, the ingest API and the OAuth return."""
    return url.startswith("/api/ingest/v1/") or url == "/api/oauth/gmail/callback" or url == "/api/session"


def test_the_real_app_mounts_every_shipped_router(real_app):
    app, _, _ = real_app
    routes = set(all_routes(app))
    assert REQUIRED_ROUTES <= routes, sorted(REQUIRED_ROUTES - routes)
    assert len(routes) >= 35


def test_every_route_refuses_a_bad_host_even_with_full_credentials(real_app):
    app, client, _ = real_app
    for method, path in all_routes(app):
        for host in BAD_HOSTS:
            response = client.request(method, concrete(path), headers={**creds(app), "Host": host}, content=b"{}")
            assert response.status_code == 403, (method, path, host, response.status_code)


def test_every_api_route_demands_the_access_token(real_app):
    app, client, _ = real_app
    checked = 0
    for method, path in all_routes(app):
        url = concrete(path)
        if not url.lower().startswith("/api") or is_special(url):
            continue
        headers = {"X-App": "1", "Origin": BASE, "Content-Type": "application/json"}
        bad = client.request(method, url, headers={**headers, "X-Access-Token": "jhp_at_" + "x" * 43}, content=b"{}")
        none = client.request(method, url, headers=headers, content=b"{}")
        assert none.status_code == 401 and bad.status_code == 401, (method, path)
        checked += 1
    assert checked >= 30


def test_every_unsafe_api_route_demands_the_csrf_headers(real_app):
    app, client, _ = real_app
    for method, path in all_routes(app):
        url = concrete(path)
        if method not in UNSAFE or not url.lower().startswith("/api") or url.startswith("/api/ingest/v1/"):
            continue
        base = {"X-Access-Token": app.state.access_token, "Content-Type": "application/json"}
        no_x_app = client.request(method, url, headers={**base, "Origin": BASE}, content=b"{}")
        no_origin = client.request(method, url, headers={**base, "X-App": "1"}, content=b"{}")
        assert no_x_app.status_code == 403 and no_origin.status_code == 403, (method, path)
        for origin in BAD_ORIGINS:
            wrong = client.request(method, url, headers={**base, "X-App": "1", "Origin": origin}, content=b"{}")
            assert wrong.status_code == 403, (method, path, origin)


def test_every_api_route_is_reachable_with_full_credentials_and_none_is_unwired(real_app):
    app, client, _ = real_app
    for method, path in all_routes(app):
        url = concrete(path)
        if path in STREAMING or not url.lower().startswith("/api") or is_special(url):
            continue
        response = client.request(method, url, headers=creds(app), content=b"{}")
        assert response.status_code not in (401, 403), (method, path)
        assert response.status_code != 503, (method, path, "a shipped route answers 'not wired'")
        assert response.status_code != 500, (method, path)


def test_healthz_needs_no_token_but_passes_the_host_guard(real_app):
    app, client, _ = real_app
    bare = client.__class__(app, base_url=BASE)
    ok = bare.get("/healthz")
    assert ok.status_code == 200 and ok.json()["status"] == "ok"
    assert ok.headers["content-security-policy"] == CSP
    for host in BAD_HOSTS:
        assert bare.get("/healthz", headers={"Host": host}).status_code == 403, host


def test_wired_services_answer_through_the_real_app(real_app):
    app, client, _ = real_app
    headers = creds(app)
    assert client.get("/api/wizard", headers=headers).status_code == 200
    assert client.get("/api/profile", headers=headers).status_code == 200
    assert client.get("/api/usage", headers=headers).json()["today_usd"] == 0
    templates = client.get("/api/templates", headers=headers).json()
    assert templates and any(t["id"] == "other" for t in templates)
    assert client.get("/api/schedule", headers=headers).status_code == 200


# ---- WP9 routes: the ingest API (bearer, extension or contrib client) and the OAuth return have their own narrow rules

INGEST_POSTS = ("/api/ingest/v1/postings", "/api/ingest/v1/events")
EXTENSION_ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


def issue_token(client, app, kind="contrib"):
    response = client.post("/api/ingest-tokens", json={"label": "test", "client": kind}, headers=creds(app))
    assert response.status_code == 201
    return response.json()["token"]


def test_the_ingest_posts_take_a_bearer_not_the_access_token_and_reach_the_handler(real_app):
    app, client, _ = real_app
    bearer = {"Authorization": "Bearer " + issue_token(client, app), "Content-Type": "application/json"}
    bare = client.__class__(app, base_url=BASE, raise_server_exceptions=False)
    for path in INGEST_POSTS:
        assert bare.post(path, json={}).status_code == 401
        assert bare.post(path, json={}, headers={"Authorization": "Bearer jhp_it_" + "A" * 43}).status_code == 401
        reached = bare.post(path, content=b"{}", headers=bearer)
        assert reached.status_code not in (401, 403, 500, 503), (path, reached.status_code)  # 4xx body error, not a guard refusal
        assert bare.post(path, content=b"{}", headers={**bearer, "Host": "evil.example"}).status_code == 403
        assert bare.post(path, content=b"{}", headers={**bearer, "Origin": "https://evil.example"}).status_code == 403


def test_a_contrib_token_is_refused_with_an_origin_and_the_extension_origin_unlocks_nothing_else(real_app):
    app, client, _ = real_app
    token = issue_token(client, app, "contrib")
    bare = client.__class__(app, base_url=BASE, raise_server_exceptions=False)
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    assert bare.post(INGEST_POSTS[0], content=b"{}", headers={**headers, "Origin": EXTENSION_ORIGIN}).status_code == 403
    for method, path in (("GET", "/api/jobs"), ("PUT", "/api/settings"), ("POST", "/api/runs"), ("GET", "/api/ingest-tokens")):
        refused = bare.request(method, path, headers={**headers, "Origin": EXTENSION_ORIGIN}, content=b"{}")
        assert refused.status_code in (401, 403), (method, path)


def test_nothing_else_under_the_ingest_prefix_gets_the_bearer_exemption(real_app):
    app, client, _ = real_app
    bearer = {"Authorization": "Bearer " + issue_token(client, app), "Content-Type": "application/json"}
    bare = client.__class__(app, base_url=BASE, raise_server_exceptions=False)
    probes = [("GET", p) for p in ("/api/ingest/v1/postings", "/api/ingest/v1/other", "/api/ingest/v1/")]
    probes += [("PUT", INGEST_POSTS[0]), ("DELETE", INGEST_POSTS[1]), ("POST", "/api/ingest/v1/other"),
               ("POST", INGEST_POSTS[0] + "/"), ("POST", "/API/ingest/v1/postings")]
    for method, path in probes:
        refused = bare.request(method, path, headers=bearer, content=b"{}")
        assert refused.status_code in (401, 403, 404, 405), (method, path, refused.status_code)
        assert refused.status_code != 200


def test_the_oauth_return_skips_only_the_token_and_only_for_a_valid_state_shaped_get(real_app):
    app, client, _ = real_app
    bare = client.__class__(app, base_url=BASE, raise_server_exceptions=False, follow_redirects=False)
    callback = "/api/oauth/gmail/callback"
    ok_shape = bare.get(callback, params={"state": "s" * 20, "code": "abc"})
    assert ok_shape.status_code in (303, 400, 409) and ok_shape.status_code != 401  # unknown state: refused by WP9, not the guard
    assert bare.get(callback, params={"state": "short"}).status_code == 400
    assert bare.get(callback, params={"state": "s" * 20, "next": "https://evil.example"}).status_code == 400
    assert bare.post(callback, content=b"{}", headers={"Content-Type": "application/json"}).status_code in (401, 403)
    assert bare.get("/api/oauth/gmail/start").status_code == 401
    assert bare.get(callback, headers={"Host": "evil.example"}, params={"state": "s" * 20}).status_code == 403
