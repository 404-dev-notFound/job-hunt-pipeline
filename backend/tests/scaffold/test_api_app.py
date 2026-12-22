"""Tests for the api stub (jhp.api.app): /healthz and router auto-discovery.

FastAPI is pinned by the contracts PR (#11) in backend/requirements.txt and is
always present in the app image (backend/requirements-lock.txt). These tests
run wherever FastAPI is installed and are skipped only on a checkout whose
requirements predate that pin.
"""
import importlib

import pytest

fastapi = pytest.importorskip("fastapi")
_TestClient = pytest.importorskip("fastapi.testclient").TestClient
BASE = "http://127.0.0.1:8765"  # the Host guard (WP1) only admits the app's own host


def TestClient(app):
    return _TestClient(app, base_url=BASE)


@pytest.fixture
def app_module():
    return importlib.import_module("jhp.api.app")


def test_healthz(app_module):
    version = importlib.import_module("jhp").__version__
    response = TestClient(app_module.create_app()).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": version}


def test_openapi_and_docs_are_not_served(app_module):
    client = TestClient(app_module.create_app())
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_discover_routers_includes_modules_exposing_router(app_module, tmp_path, monkeypatch):
    package_dir = tmp_path / "fake_routers"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "b_mod.py").write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/probe-b')\ndef b():\n    return {'b': 1}\n",
        encoding="utf-8",
    )
    (package_dir / "a_helpers.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    package = importlib.import_module("fake_routers")
    found = app_module.discover_routers(package)
    assert len(found) == 1 and isinstance(found[0], fastapi.APIRouter)
    monkeypatch.setattr(app_module, "discover_routers", lambda pkg=package: found)
    assert TestClient(app_module.create_app()).get("/probe-b").json() == {"b": 1}


def test_shipped_routers_are_all_api_routers(app_module):
    # Packages add router modules over time (WP6: runs, schedule, tasks, events), so this no longer expects an empty list.
    assert all(isinstance(r, fastapi.APIRouter) for r in app_module.discover_routers())
