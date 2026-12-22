"""A TestClient that passes the WP1 request guards (Host, X-App, Origin, access token) for tests of other routers.

The app is built without its lifespan in these tests, so the access token is set directly on `app.state`.
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = "http://127.0.0.1:8765"
TEST_TOKEN = "jhp_at_" + "t" * 43


def guarded_client(app: FastAPI, **kwargs) -> TestClient:
    app.state.access_token = TEST_TOKEN
    client = TestClient(app, base_url=BASE, **kwargs)
    client.headers.update({"X-App": "1", "Origin": BASE, "X-Access-Token": TEST_TOKEN})
    return client
