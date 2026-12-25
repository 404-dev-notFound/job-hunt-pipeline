"""The built SPA is served by the api itself, behind the same guards as every route (WP11)."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from jhp import init_main
from jhp.api.app import create_app
from jhp.api.guards import CSP
from jhp.api.spa import resolve_static_dir
from jhp.core.config import load_config
from tests.api_core.conftest import BASE

INDEX = "<!doctype html><html><head><title>Test shell</title></head><body><div id=root></div>" \
        '<script type="module" src="/assets/app-abc123.js"></script></body></html>'
SECRET_FILE = "do-not-serve"


@pytest.fixture
def dist(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX, encoding="utf-8")
    (root / "assets" / "app-abc123.js").write_text("console.log('shell')", encoding="utf-8")
    (root / "assets" / "app-abc123.css").write_text("body{margin:0}", encoding="utf-8")
    (root / "assets" / "font-abc123.woff2").write_bytes(b"wOF2\x00\x01")
    (root / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    (root / ".hidden").write_text("nope", encoding="utf-8")
    (tmp_path / SECRET_FILE).write_text("outside the static root", encoding="utf-8")
    return root


@pytest.fixture
def spa(tmp_path, dist):
    secrets_dir = tmp_path / "secrets"
    init_main.ensure_secrets(secrets_dir)
    (tmp_path / "workspace" / "applications").mkdir(parents=True)
    config = load_config({
        "JHP_DATA_DIR": str(tmp_path / "data"), "JHP_SECRETS_DIR": str(secrets_dir),
        "JHP_WORKSPACE_DIR": str(tmp_path / "workspace"), "JHP_ENV": "test",
    })
    app = create_app(config, static_dir=dist)
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as bare:
        yield bare, app.state.access_token, app


def assert_hardened(response):
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_the_csp_is_the_strict_one():
    assert CSP == ("default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; "
                   "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def test_root_serves_the_shell_with_strict_csp_and_nosniff(spa):
    client, _, _ = spa
    response = client.get("/")
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    assert_hardened(response)


@pytest.mark.parametrize("path", ["/jobs/123", "/jobs/J-0001", "/settings", "/setup/privacy", "/jobs/123/"])
def test_deep_links_fall_back_to_the_shell(spa, path):
    client, _, _ = spa
    response = client.get(path)
    assert response.status_code == 200
    assert response.text == INDEX
    assert_hardened(response)


def test_hashed_assets_are_immutable_and_typed(spa):
    client, _, _ = spa
    js = client.get("/assets/app-abc123.js")
    assert js.status_code == 200 and js.text == "console.log('shell')"
    assert js.headers["content-type"].startswith("text/javascript")
    assert js.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert_hardened(js)
    assert client.get("/assets/app-abc123.css").headers["content-type"].startswith("text/css")
    assert client.get("/assets/font-abc123.woff2").headers["content-type"] == "font/woff2"
    svg = client.get("/favicon.svg")
    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert svg.headers["cache-control"] == "no-cache"


def test_a_missing_file_is_a_404_never_the_shell(spa):
    client, _, _ = spa
    for path in ("/assets/missing.js", "/robots.txt", "/assets/", "/.hidden", "/assets/.hidden"):
        response = client.get(path)
        assert response.status_code == 404, path
        assert INDEX not in response.text
        assert_hardened(response)


@pytest.mark.parametrize("path", [
    "/../do-not-serve", "/..%2fdo-not-serve", "/%2e%2e/do-not-serve", "/assets/../../do-not-serve",
    "/assets/%2e%2e/%2e%2e/do-not-serve", "/assets/..%5c..%5cdo-not-serve", "/%00", "/assets/app-abc123.js%00.png",
])
def test_traversal_never_leaves_the_static_root(spa, path):
    client, _, _ = spa
    response = client.get(path)
    assert "outside the static root" not in response.text
    # An HTTP client may normalise `/../x` to `/x` (a client-side route): then it is the shell, nothing else.
    assert response.status_code in (200, 400, 404)
    if response.status_code == 200:
        assert response.text == INDEX


def asgi_get(app, path):
    """GET `path` through the app with the raw ASGI path, as an HTTP client would never send it."""
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": [(b"host", b"127.0.0.1:8765")], "app": app, "scheme": "http", "http_version": "1.1",
             "server": ("127.0.0.1", 8765), "client": ("127.0.0.1", 1), "root_path": ""}
    asyncio.run(app(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def test_api_paths_are_never_shadowed_by_the_shell(spa):
    client, token, app = spa
    # Unknown API paths: 401 without the token, 404 JSON (not the shell) with it, in any spelling.
    for path in ("/api/jobs", "/api/nope", "/API/jobs", "/api", "/api/"):
        assert client.get(path).status_code == 401, path
    assert asgi_get(app, "//api/jobs") == 401  # a double slash is not a way round the token
    authed = {"X-Access-Token": token}
    for path in ("/api/nope", "/api/jobs/deeply/nested", "/api", "/api/"):
        response = client.get(path, headers=authed)
        assert response.status_code == 404, path
        assert INDEX not in response.text
        assert response.headers["content-type"].startswith("application/json")
    assert client.get("/api/jobs", headers=authed).status_code == 200
    assert client.get("/api/version", headers=authed).json()["app_version"]
    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/healthz").headers["content-type"].startswith("application/json")


def test_the_shell_is_get_only(spa):
    client, token, _ = spa
    for method in ("post", "put", "delete", "patch"):
        response = getattr(client, method)("/jobs/123", headers={"X-App": "1", "Origin": BASE, "X-Access-Token": token})
        assert response.status_code in (404, 405), method
        assert INDEX not in response.text
    assert client.options("/jobs/123").status_code in (404, 405)


def test_the_shell_still_passes_the_host_guard(spa):
    client, _, _ = spa
    for host in ("evil.example", "127.0.0.1:9999", "localhost:8765.evil.example"):
        assert client.get("/", headers={"Host": host}).status_code == 403, host
        assert client.get("/jobs/123", headers={"Host": host}).status_code == 403, host


def test_no_dist_means_no_shell_but_the_api_still_works(tmp_path):
    secrets_dir = tmp_path / "secrets"
    init_main.ensure_secrets(secrets_dir)
    (tmp_path / "workspace" / "applications").mkdir(parents=True)
    config = load_config({
        "JHP_DATA_DIR": str(tmp_path / "data"), "JHP_SECRETS_DIR": str(secrets_dir),
        "JHP_WORKSPACE_DIR": str(tmp_path / "workspace"), "JHP_ENV": "test",
    })
    app = create_app(config, static_dir=tmp_path / "missing-dist")
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as client:
        assert client.get("/").status_code == 404
        assert client.get("/healthz").status_code == 200


def test_resolve_static_dir_requires_an_index(tmp_path):
    assert resolve_static_dir(tmp_path) is None
    (tmp_path / "index.html").write_text(INDEX, encoding="utf-8")
    assert resolve_static_dir(tmp_path) == tmp_path.resolve()
    assert resolve_static_dir(tmp_path / "nope") is None


@pytest.mark.parametrize("path", ["/" + "a" * 5000 + ".js", "/assets/" + "b" * 300 + ".css", "/" + "/".join(["d"] * 400) + ".png",
                                  "/assets/" + "x" * 255 + ".js", "/%E0%A4%A.js"])
def test_absurd_file_names_are_a_404_never_a_500(spa, path):
    client, _, _ = spa
    response = client.get(path)
    assert response.status_code == 404


def test_a_link_inside_the_static_root_never_serves_a_file_outside_it(tmp_path, dist):
    """The containment check on the resolved path: the name is clean, only the target is outside."""
    import os

    from jhp.api.spa import _safe_file
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keys.txt").write_text("outside the static root", encoding="utf-8")
    if os.name == "nt":  # a junction needs no privilege, a symlink does
        import _winapi
        _winapi.CreateJunction(str(outside), str(dist / "linked"))
    else:
        (dist / "linked").symlink_to(outside, target_is_directory=True)
        (dist / "keys.txt").symlink_to(outside / "keys.txt")
        assert _safe_file(dist.resolve(), "keys.txt") is None
    assert (dist / "linked" / "keys.txt").is_file()
    assert _safe_file(dist.resolve(), "linked/keys.txt") is None
    assert _safe_file(dist.resolve(), "favicon.svg") is not None


@pytest.mark.parametrize("error", [OSError(36, "File name too long"), ValueError("embedded null byte")])
def test_a_file_system_error_is_a_404(spa, monkeypatch, error):
    from pathlib import Path
    client, _, _ = spa

    def broken(self, *args, **kwargs):
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(Path, "is_file", broken)
        response = client.get("/favicon.svg")
    assert response.status_code == 404 and response.json() == {"detail": "not found"}
