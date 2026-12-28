from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import tables
from contracts.api_models import IntegrationInfo
from contracts.models import IngestEvent
from jhp.api.routers import integrations as integrations_router
from jhp.api.routers import oauth as oauth_router
from jhp.integrations.walls import WallLog
from jhp.integrations.wiring import IntegrationServices

from .conftest import table_rows
from .fake_google import FakeGoogle


@pytest.fixture
def services(engine, clock, secrets_store, settings_repo):
    return IntegrationServices.create(engine, secrets_store, settings_repo, clock=clock)


@pytest.fixture
def client(services):
    app = FastAPI()
    app.include_router(integrations_router.router)
    app.include_router(oauth_router.router)
    app.state.integration_services = services
    return TestClient(app, base_url="http://127.0.0.1:8765", follow_redirects=False)


def test_defaults_for_every_integration_validate_against_the_contract(client):
    for name in ("alerts", "gmail", "apollo", "tiers"):
        response = client.get(f"/api/integrations/{name}")
        assert response.status_code == 200, name
        info = IntegrationInfo.model_validate(response.json())
        assert info.name == name and info.status == ("ok" if name == "tiers" else "off")
    assert client.get("/api/integrations/tiers").json()["config"] == {
        "name": "tiers", "t0": True, "t1": True, "t2": False, "t3": False, "t4": False}


def test_unknown_integration_is_422(client):
    assert client.get("/api/integrations/slack").status_code == 422


def test_put_alerts_and_gmail_round_trip(client):
    alerts = {"name": "alerts", "enabled": True, "feeds": ["https://www.google.com/alerts/feeds/1/2"]}
    assert client.put("/api/integrations/alerts", json=alerts).json()["config"] == alerts
    assert client.get("/api/integrations/alerts").json()["config"] == alerts
    gmail = {"name": "gmail", "enabled": True, "sender_allowlist": ["jobalerts-noreply@linkedin.com"]}
    assert client.put("/api/integrations/gmail", json=gmail).json()["config"] == {**gmail, "send_followups": False}


def test_name_in_path_must_match_body(client):
    assert client.put("/api/integrations/alerts", json={"name": "gmail", "enabled": True, "sender_allowlist": []}).status_code == 422


def test_alert_feeds_must_be_public_https(client):
    for feed in ("http://www.google.com/alerts/feeds/1", "https://127.0.0.1/feed", "https://intranet/feed"):
        response = client.put("/api/integrations/alerts", json={"name": "alerts", "enabled": True, "feeds": [feed]})
        assert response.status_code == 422, feed


def test_disabling_gmail_queues_a_revoke_task(client, engine):
    client.put("/api/integrations/gmail", json={"name": "gmail", "enabled": True, "sender_allowlist": ["a@example.com"]})
    assert table_rows(engine, tables.tasks) == []
    client.put("/api/integrations/gmail", json={"name": "gmail", "enabled": False, "sender_allowlist": ["a@example.com"]})
    assert [t["kind"] for t in table_rows(engine, tables.tasks)] == ["gmail_revoke"]


def test_apollo_and_tiers_go_through_the_settings_repo(client, settings_repo):
    body = {"name": "apollo", "enabled": True, "credits_per_run": 4, "credits_per_day": 8}
    assert client.put("/api/integrations/apollo", json=body).json()["config"] == body
    assert settings_repo.settings.apollo.credits_per_day == 8 and settings_repo.settings.apollo.enabled
    assert client.put("/api/integrations/apollo", json={**body, "credits_per_day": 21}).status_code == 422
    tiers = {"name": "tiers", "t0": True, "t1": True, "t2": True, "t3": False, "t4": False}
    assert client.put("/api/integrations/tiers", json=tiers).json()["config"] == tiers
    assert settings_repo.settings.sources_tiers.t2 is True and settings_repo.settings.sources_tiers.t3 is False


def test_turning_a_risky_tier_on_re_enables_paused_sources(client, services):
    walls = WallLog(services.engine, services.clock)
    for _ in range(3):
        walls.record(IngestEvent(type="wall", source="linkedin", wall="login", url="https://www.linkedin.com/x",
                                 at="2026-12-09T10:00:00Z", evidence="login"))
    assert walls.is_paused("linkedin")
    services.clock.advance(minutes=1)
    client.put("/api/integrations/tiers", json={"name": "tiers", "t0": True, "t1": True, "t2": False, "t3": True, "t4": False})
    assert not walls.is_paused("linkedin")


def test_oauth_start_redirects_to_google_with_pkce(client, secrets_store):
    secrets_store.put("gmail:client_id", "cid.apps.example.com")
    secrets_store.put("gmail:client_secret", "s")
    response = client.get("/api/oauth/gmail/start")
    assert response.status_code == 307
    location = urlsplit(response.headers["location"])
    assert location.netloc == "accounts.google.com" and parse_qs(location.query)["code_challenge_method"] == ["S256"]


def test_oauth_start_without_client_credentials_is_a_clear_409(client):
    response = client.get("/api/oauth/gmail/start")
    assert response.status_code == 409 and "client id" in response.json()["detail"]


def test_oauth_callback_requires_state_and_redirects_to_settings(client, secrets_store, engine):
    secrets_store.put("gmail:client_id", "cid.apps.example.com")
    secrets_store.put("gmail:client_secret", "s")
    assert client.get("/api/oauth/gmail/callback").status_code == 422
    bad = client.get("/api/oauth/gmail/callback", params={"state": "s" * 40, "code": "c"})
    assert bad.status_code == 303 and bad.headers["location"] == "/settings?gmail=invalid"
    google = FakeGoogle()
    fields = google.begin_auth(client.get("/api/oauth/gmail/start").headers["location"])
    ok = client.get("/api/oauth/gmail/callback", params={"state": fields["state"], "code": fields["code"]})
    assert ok.status_code == 303 and ok.headers["location"] == "/settings?gmail=connecting"
    assert [t["kind"] for t in table_rows(engine, tables.tasks)] == ["gmail_exchange"]
    denied = client.get("/api/oauth/gmail/callback", params={"state": "z" * 40, "error": "access_denied"})
    assert denied.headers["location"] == "/settings?gmail=invalid"


def test_oauth_responses_are_not_cacheable(client, secrets_store):
    secrets_store.put("gmail:client_id", "c")
    secrets_store.put("gmail:client_secret", "s")
    assert client.get("/api/oauth/gmail/start").headers["cache-control"] == "no-store"
    assert client.get("/api/oauth/gmail/callback", params={"state": "x" * 40}).headers["cache-control"] == "no-store"
