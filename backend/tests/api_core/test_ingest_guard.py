"""The ingest exemption is exactly `POST /api/ingest/v1/postings` and `POST /api/ingest/v1/events`.

Everything else under /api/ingest/v1/ (other methods, other paths, every spelling of those two) gets the full guard:
access token and, for unsafe methods, X-App + app Origin. Requests are driven through the ASGI app directly so odd
paths (`//`, `./`, `%2e`) and odd headers (duplicates, a trailing newline) reach the guard exactly as written.
"""
import asyncio
import itertools

import pytest
from fastapi import Request
from fastapi.routing import APIRoute

from tests.api_core.conftest import BASE, EXTENSION_ID, make_env

EXT = "chrome-extension://" + EXTENSION_ID
OTHER_ID = "ponmlkjihgfedcbaponmlkjihgfedcba"
BEARER = "Bearer jhp_it_" + "A" * 43
TOKEN = "jhp_at_" + "t" * 43
EXACT = ("/api/ingest/v1/postings", "/api/ingest/v1/events")
METHODS = ("GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE")
VARIANTS = (
    "/api/ingest/v1/postings/", "/API/ingest/v1/postings", "/api/INGEST/v1/postings", "/Api/Ingest/V1/Postings",
    "//api/ingest/v1/postings", "///api/ingest/v1/postings", "/api/ingest/v1/./postings", "/api/ingest/v1/%2e/postings",
    "/api/ingest/v1/postings/x", "/api/ingest/v1/postings%2Fx", "/api/ingest/v1/postings;x", "/api/ingest/v1/capture",
    "/api/ingest/v1/", "/api/ingest/v1", "/api/ingest/v1/events/", "/api/ingest/v2/postings", "/api/ingest/postings",
    "/api/ingest/v1/postings.json", "/api/ingest/v1//postings", "/api/ingest/v1/../v1/postings",
)


def build(tmp_path, extension_id=EXTENSION_ID):
    config, app = make_env(tmp_path, extension_id)
    reached: list[tuple[str, str]] = []

    async def probe(rest: str, request: Request):
        reached.append((request.method, request.url.path))
        return {"reached": True}

    # First in line, ahead of the real ingest router: these tests judge the guard, not WP9's handlers.
    app.router.routes.insert(0, APIRoute("/api/ingest/v1/{rest:path}", probe, methods=list(METHODS)))
    app.state.access_token = TOKEN
    return app, reached


def call(app, method, path, headers=None, body=b""):
    """Run one request through the whole ASGI stack; returns (status, response headers, body)."""
    raw = [(b"host", b"127.0.0.1:8765"), *[(k.lower().encode(), v.encode("latin-1")) for k, v in (headers or [])]]
    if body:
        raw.append((b"content-length", str(len(body)).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
             "raw_path": path.encode(), "query_string": b"", "scheme": "http", "server": ("127.0.0.1", 8765),
             "client": ("127.0.0.1", 1), "root_path": "", "app": app, "headers": raw, "state": {}}
    out = {}
    chunks = []
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"], out["headers"] = message["status"], {k.decode(): v.decode() for k, v in message["headers"]}
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    asyncio.run(app(scope, receive, send))
    return out["status"], out["headers"], b"".join(chunks)


JSON = ("content-type", "application/json")
INGEST_OK = [JSON, ("authorization", BEARER)]


@pytest.fixture
def ingest(tmp_path):
    return build(tmp_path)


# ------------------------------------------------------------------ the two exempt routes

@pytest.mark.parametrize("path", EXACT)
def test_exact_ingest_posts_pass_with_a_bearer_and_no_other_credential(ingest, path):
    app, reached = ingest
    for origin in ([], [("origin", EXT)]):
        status, headers, _ = call(app, "POST", path, INGEST_OK + origin, b"{}")
        assert status == 200
        assert not any(k.startswith("access-control-") for k in headers)  # no CORS surface at all
    assert reached == [("POST", path)] * 2


@pytest.mark.parametrize("path", EXACT)
@pytest.mark.parametrize("origin", ["null", "chrome-extension://" + OTHER_ID, "https://evil.example", BASE, "chrome-extension://",
                                    "CHROME-EXTENSION://" + EXTENSION_ID, EXT + "/", EXT + ".evil.example", " " + EXT])
def test_ingest_origin_must_be_absent_or_exactly_the_extension(ingest, path, origin):
    app, reached = ingest
    status, headers, _ = call(app, "POST", path, [*INGEST_OK, ("origin", origin)], b"{}")
    assert status == 403 and not reached
    assert not any(k.startswith("access-control-") for k in headers)


def test_empty_extension_id_refuses_every_extension_origin_but_not_the_cli(tmp_path):
    app, reached = build(tmp_path, "")
    assert call(app, "POST", EXACT[0], INGEST_OK, b"{}")[0] == 200
    for origin in (EXT, "chrome-extension://", "chrome-extension://undefined"):
        assert call(app, "POST", EXACT[0], [*INGEST_OK, ("origin", origin)], b"{}")[0] == 403


@pytest.mark.parametrize("auth", [None, "Basic abc", "Bearer short", "Bearer jhp_at_" + "A" * 43, "bearer jhp_it_" + "A" * 43,
                                  "Bearer jhp_it_" + "A" * 42, "Bearer jhp_it_" + "A" * 44, BEARER + "\n", BEARER + " ",
                                  " " + BEARER, BEARER + "\r\n", "Bearer  jhp_it_" + "A" * 43, "Bearer jhp_it_" + "A" * 42 + "!"])
def test_bearer_must_match_exactly_including_no_trailing_newline(ingest, auth):
    app, reached = ingest
    headers = [JSON, *([("authorization", auth)] if auth is not None else [])]
    assert call(app, "POST", EXACT[0], headers, b"{}")[0] == 401 and not reached


def test_two_authorization_headers_are_refused_so_guard_and_route_cannot_disagree(ingest):
    app, reached = ingest
    two = [JSON, ("authorization", BEARER), ("authorization", "Bearer jhp_it_" + "B" * 43)]
    assert call(app, "POST", EXACT[0], two, b"{}")[0] == 401 and not reached


def test_ingest_still_enforces_host_content_type_and_body_cap(ingest):
    app, reached = ingest
    assert call(app, "POST", EXACT[0], [*INGEST_OK, ("host", "evil.example")], b"{}")[0] == 403
    assert call(app, "POST", EXACT[0], [("content-type", "text/plain"), ("authorization", BEARER)], b"a=1")[0] == 415
    assert call(app, "POST", EXACT[0], [("authorization", BEARER)], b"{}")[0] == 415
    assert call(app, "POST", EXACT[0], INGEST_OK, b"{" + b"a" * (512 * 1024 + 1) + b"}")[0] == 413
    assert not reached


# ------------------------------------------------------------------ everything else gets the full guard

def _exempt(method, path):
    return method == "POST" and path in EXACT


@pytest.mark.parametrize("method,path", [(m, p) for m, p in itertools.product(METHODS, (*EXACT, *VARIANTS)) if not _exempt(m, p)])
def test_no_other_method_or_spelling_is_exempt_with_a_bearer_alone(ingest, method, path):
    """A bearer (or the extension origin) is not an access token and does not skip X-App for unsafe methods."""
    app, reached = ingest
    for extra in ([], [("origin", EXT)], [("origin", "null")]):
        status, _, _ = call(app, method, path, [JSON, ("authorization", BEARER), *extra], b"{}" if method not in ("GET", "HEAD", "OPTIONS") else b"")
        assert status in (401, 403, 404), (method, path, status)
        if "ingest" in path.lower() or path.startswith("//"):
            assert status != 200
    assert not reached, (method, path)


@pytest.mark.parametrize("path", [*EXACT, *VARIANTS])
def test_get_without_credentials_never_reaches_any_ingest_path(ingest, path):
    app, reached = ingest
    for method in ("GET", "HEAD"):
        assert call(app, method, path)[0] in (401, 404) and call(app, method, path, [("origin", EXT)])[0] in (401, 404)
        assert call(app, method, path, [("authorization", BEARER)])[0] in (401, 404)
    assert not reached


@pytest.mark.parametrize("path", [p for p in VARIANTS if p.lower().lstrip("/").startswith("api")])
def test_exact_post_requirements_do_not_carry_over_to_spelling_variants(ingest, path):
    app, reached = ingest
    status = call(app, "POST", path, [*INGEST_OK, ("origin", EXT)], b"{}")[0]
    assert status in (401, 403, 404) and not reached


def test_other_ingest_paths_work_with_the_full_guard(ingest):
    app, reached = ingest
    csrf = [("x-app", "1"), ("origin", BASE), ("x-access-token", TOKEN), JSON]
    assert call(app, "GET", "/api/ingest/v1/other", [("x-access-token", TOKEN)])[0] == 200
    assert call(app, "PUT", "/api/ingest/v1/other", csrf, b"{}")[0] == 200
    assert call(app, "POST", "/api/ingest/v1/other", csrf, b"{}")[0] == 200
    assert call(app, "POST", "/api/ingest/v1/postings/", csrf, b"{}")[0] == 200  # trailing slash = a different, guarded path
    assert [m for m, _ in reached] == ["GET", "PUT", "POST", "POST"]


def test_preflight_from_any_origin_gets_the_normal_guard_result_and_no_cors_headers(ingest):
    app, reached = ingest
    for path in (*EXACT, "/api/ingest/v1/other"):
        for origin in (EXT, "https://evil.example", "null", BASE):
            status, headers, _ = call(app, "OPTIONS", path, [
                ("origin", origin), ("access-control-request-method", "POST"), ("access-control-request-private-network", "true"),
                ("access-control-request-headers", "authorization, content-type")])
            assert status == 401
            assert not any(k.startswith("access-control-") for k in headers)
    assert not reached


def test_extension_origin_unlocks_no_other_path(tmp_path):
    app, reached = build(tmp_path)
    for method, path in (("PUT", "/api/settings"), ("POST", "/api/export"), ("DELETE", "/api/secrets/apollo"),
                         ("POST", "/api/delete-everything"), ("POST", "/api/ingest-tokens"), ("GET", "/api/jobs")):
        status, headers, _ = call(app, method, path, [JSON, ("origin", EXT), ("x-app", "1"), ("x-access-token", TOKEN)], b"{}")
        assert status in (403,) or (method == "GET" and status in (200, 401)) or status == 503, (method, path, status)
    assert call(app, "GET", "/api/jobs", [("origin", EXT)])[0] == 401


# ------------------------------------------------------------------ siblings, normalisation and the future status route

SIBLINGS = (
    "/api/ingest/v1/status", "/api/ingest/v1/status/", "/api/ingest/v1/posting", "/api/ingest/v1/postings2", "/api/ingest/v1/postings-x",
    "/api/ingest/v1/event", "/api/ingest/v1/events/wall", "/api/ingest/v1/tokens", "/api/ingest", "/api/ingest-tokens", "/api/ingest-tokens/1",
)
RESPELLINGS = (
    "/api/ingest/v1/postings//", "/api/ingest/v1/events//", "/api/ingest/v1/Postings", "/api/ingest/v1/POSTINGS", "/api/ingest/v1/EVENTS",
    "/api/ingest/V1/events", "/api//ingest/v1/postings", "/api/ingest//v1/events", "/api/ingest/v1//events", "//api/ingest/v1/events",
    "/api/ingest/v1/postings/..", "/api/ingest/v1/postings/../", "/api/ingest/v1/postings/../postings", "/api/ingest/v1/events/../postings",
    "/api/ingest/v1/postings/.", "/api/ingest/v1/postings/../../../settings", "/api/settings/../ingest/v1/postings", "/x/../api/ingest/v1/events",
    "/api/ingest/v1/postings/%2e%2e", "/api/ingest/v1/%70ostings", "/api/ingest/v1/postings%00", "/api/ingest/v1/postings\x00", "/api/ingest/v1/postings ",
    " /api/ingest/v1/postings", "/api/ingest/v1/postings\n", "/api/ingest/v1/postings\t", "\\api\\ingest\\v1\\postings", "/api/ingest/v1\\postings",
    "/api/ingest/v1/postings?", "/api/ingest/v1/postings?x=1", "/api/ingest/v1/postings#x", "/api/ingest/v1/posting\u017f", "/api/ingest/v1/event\uff53",
)


def test_the_exemption_is_exactly_two_paths():
    from jhp.api import guards

    assert guards.INGEST_ROUTES == set(EXACT)


@pytest.mark.parametrize("path", [*SIBLINGS, *RESPELLINGS])
def test_siblings_and_respellings_get_no_ingest_exemption(ingest, path):
    """A valid-looking bearer plus the extension origin opens the two exact POSTs and nothing that resembles them."""
    app, reached = ingest
    for method in METHODS:
        for origin in ([], [("origin", EXT)]):
            body = b"{}" if method in ("POST", "PUT", "PATCH", "DELETE") else b""
            status, headers, _ = call(app, method, path, INGEST_OK + origin, body)
            assert status in (401, 403, 404), (method, path, status)
            assert method in ("GET", "HEAD", "OPTIONS") or status == 403, "an unsafe method stops at the X-App check"
            assert not any(k.startswith("access-control-") for k in headers)
    assert not reached


@pytest.mark.parametrize("path", EXACT)
def test_the_query_string_cannot_widen_or_break_the_exemption(ingest, path):
    """ASGI splits the query from the path, so `?` never changes which rule applies."""
    app, reached = ingest
    assert call(app, "POST", path, INGEST_OK, b"{}")[0] == 200
    assert call(app, "GET", path, INGEST_OK)[0] == 401
    assert reached == [("POST", path)]


def test_the_planned_status_route_needs_the_access_token_until_it_gets_its_own_exact_rule(ingest):
    """GET /api/ingest/v1/status is contract-only so far. Whoever implements it adds one exact (method, path) rule."""
    app, reached = ingest
    path = "/api/ingest/v1/status"
    assert call(app, "GET", path, [("authorization", BEARER)])[0] == 401 and not reached
    assert call(app, "GET", path, [("x-access-token", TOKEN)])[0] == 200


def test_the_real_ingest_router_answers_only_the_two_posts_with_a_bearer(tmp_path):
    """The shipped app with its real routes: no redirect_slashes or path normalisation leads back to an ingest handler."""
    _config, app = make_env(tmp_path, EXTENSION_ID)
    app.state.access_token = TOKEN
    for path in EXACT:
        assert call(app, "POST", path, INGEST_OK, b"{}")[0] not in (403, 404, 405, 307), "reaches the route (503 or 401 there)"
    for path in (*SIBLINGS, *RESPELLINGS, *VARIANTS):
        status, headers, _ = call(app, "POST", path, INGEST_OK, b"{}")
        assert status == 403 and "location" not in headers, (path, status)
