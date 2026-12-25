"""WP9 against the REAL database engine and the REAL encrypted SecretStore (jhp.db), not the in-memory fakes."""
from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import tables
from jhp import init_main
from jhp.api.routers import oauth as oauth_router
from jhp.core import crypto
from jhp.db.engine import create_db_engine
from jhp.db.migrate import upgrade_database
from jhp.db.secret_store import DbSecretStore
from contracts.models import SECRET_NAMES
from jhp.integrations import gmail_oauth
from jhp.integrations.safe_http import SafeFetcher
from jhp.integrations.store import IntegrationsStore
from jhp.integrations.wiring import IntegrationServices
from jhp.worker.handlers import integrations as handlers

from .conftest import FakeClock, FakeSettingsRepo, table_rows
from .fake_google import FakeGoogle


@pytest.fixture
def real(tmp_path):
    engine = create_db_engine(tmp_path / "app.sqlite")
    upgrade_database(engine, tmp_path / "backups")
    init_main.ensure_secrets(tmp_path / "keys")
    store = DbSecretStore(engine, crypto.load_master_key(tmp_path / "keys" / "master.key"))
    store.ensure_keycheck()
    services = IntegrationServices.create(engine, store, FakeSettingsRepo(), clock=FakeClock())
    yield services
    engine.dispose()


@pytest.fixture
def client(real):
    app = FastAPI()
    app.include_router(oauth_router.router)
    app.state.integration_services = real
    return TestClient(app, base_url="http://127.0.0.1:8765", follow_redirects=False)


def _credentials(real):
    real.secrets.put("gmail:client_id", "cid.apps.example.com")
    real.secrets.put("gmail:client_secret", "example-client-secret")


def test_start_on_a_store_that_does_not_know_the_pending_secret_is_a_clear_409_and_writes_nothing(real, client, monkeypatch):
    """Fail-closed intent: a secret store that rejects the pending name (an older app version) changes nothing."""
    monkeypatch.setattr(gmail_oauth, "PENDING_SECRET", "gmail:name_the_store_does_not_know")
    assert "gmail:name_the_store_does_not_know" not in SECRET_NAMES
    _credentials(real)
    response = client.get("/api/oauth/gmail/start")
    assert response.status_code == 409 and "newer version" in response.json()["detail"]
    assert IntegrationsStore(real.engine).get("gmail_oauth") is None
    assert [i.name for i in real.secrets.list_info()] == ["gmail:client_id", "gmail:client_secret"]


def test_start_succeeds_with_the_real_store_because_the_contract_knows_gmail_oauth_pending(real, client):
    assert gmail_oauth.PENDING_SECRET == "gmail:oauth_pending" and gmail_oauth.PENDING_SECRET in SECRET_NAMES
    _credentials(real)
    response = client.get("/api/oauth/gmail/start")
    assert response.status_code == 307 and response.headers["location"].startswith("https://accounts.google.com/")
    assert real.secrets.get("gmail:oauth_pending")  # the PKCE verifier is stored encrypted
    assert IntegrationsStore(real.engine).get("gmail_oauth") is not None
    assert [i.name for i in real.secrets.list_info()] == ["gmail:client_id", "gmail:client_secret"]  # internal: never listed


def test_callback_with_an_unknown_state_creates_no_row_and_never_fails(real, client):
    for i in range(5):
        response = client.get("/api/oauth/gmail/callback", params={"state": f"unknown-state-{i}" * 3, "code": "x"})
        assert response.status_code == 303 and response.headers["location"] == "/settings?gmail=invalid"
    assert IntegrationsStore(real.engine).get("gmail_oauth") is None
    assert table_rows(real.engine, tables.tasks) == []


def test_a_leftover_pending_row_cannot_break_the_sync_even_when_secret_storage_lacks_the_name(real):
    google = FakeGoogle()
    _credentials(real)
    real.secrets.put("gmail:client_id", google.client_id)
    real.secrets.put("gmail:client_secret", google.client_secret)
    real.secrets.put("gmail:refresh_token", google.refresh_token)
    store = IntegrationsStore(real.engine)
    store.put("gmail", {"name": "gmail", "enabled": True, "sender_allowlist": ["jobalerts-noreply@linkedin.com"]}, status="ok")
    store.put("gmail_oauth", {"pending": {"a" * 64: {"expires_at": "2020-01-01T00:00:00Z", "code": False}}}, status="internal")
    fetcher = SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(google.handler),
                          allowed_hosts=frozenset({"oauth2.googleapis.com", "gmail.googleapis.com"}))
    from jhp.integrations.gmail import GmailIntegration

    result = GmailIntegration(real, fetcher).poll()
    assert result.queued == 0 and result.skipped == 0  # no ValueError, the sync ran


def test_gmail_never_enabled_means_polling_touches_nothing(real):
    from jhp.integrations.gmail import GmailIntegration

    IntegrationsStore(real.engine).put("gmail_oauth", {"pending": {}}, status="internal")
    assert GmailIntegration(real).poll().queued == 0


def test_a_failing_gmail_source_does_not_take_the_rss_source_down(real, monkeypatch):
    sample = (__import__("pathlib").Path(__file__).parent / "samples" / "google_alerts.atom").read_bytes()

    def feed(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sample)

    IntegrationsStore(real.engine).put("alerts", {"name": "alerts", "enabled": True, "feeds": ["https://www.google.com/alerts/feeds/1/2"]},
                                       status="ok")
    ctx = handlers.HandlerContext(
        services=real, scanner=None,
        fetcher_for=lambda purpose: SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(feed)))

    def boom(self, *_args):
        raise ValueError("unknown secret name")

    monkeypatch.setattr("jhp.integrations.gmail.GmailIntegration.read_new_postings", boom)
    postings = handlers.AlertsSourceImpl(ctx).poll()
    assert len(postings) == 2, "the RSS postings survive a Gmail failure of any kind"
    assert handlers.poll_alerts(ctx).gmail_error == "ValueError"
