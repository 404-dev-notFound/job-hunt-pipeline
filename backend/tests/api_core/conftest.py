from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from contracts.ports import JobSourceRef, JobUpsert
from jhp import init_main
from jhp.api.app import create_app
from jhp.core.config import load_config

BASE = "http://127.0.0.1:8765"
EXTENSION_ID = "abcdefghijklmnopabcdefghijklmnop"
WP9_PREFIXES = ("/api/ingest", "/api/integrations/", "/api/oauth/", "/api/import/", "/api/paste")


@dataclass
class Env:
    config: object
    app: object
    client: TestClient   # authorised: X-App, Origin, access token
    bare: TestClient     # no guard headers at all
    token: str

    @property
    def services(self):
        return self.app.state.services


def make_env(tmp_path, extension_id=EXTENSION_ID):
    secrets_dir = tmp_path / "secrets"
    init_main.ensure_secrets(secrets_dir)
    (tmp_path / "workspace" / "applications").mkdir(parents=True)
    config = load_config({
        "JHP_DATA_DIR": str(tmp_path / "data"), "JHP_SECRETS_DIR": str(secrets_dir),
        "JHP_WORKSPACE_DIR": str(tmp_path / "workspace"), "JHP_ENV": "test", "JHP_EXTENSION_ID": extension_id,
    })
    # These tests exercise the guards and WP1's own routes against probe routes. WP9's routers (ingest, integrations,
    # OAuth, imports) need `app.state.integration_services` (wired by WP11) and have their own tests in
    # tests/integrations, so they are left out of the app built here.
    import jhp.api.app as app_module

    real_discover = app_module.discover_routers

    def without_wp9(*args, **kwargs):
        return [r for r in real_discover(*args, **kwargs)
                if not any(str(getattr(route, "path", "")).startswith(WP9_PREFIXES) for route in r.routes)]

    app_module.discover_routers = without_wp9
    try:
        app = create_app(config)
    finally:
        app_module.discover_routers = real_discover
    return config, app


@pytest.fixture
def env(tmp_path):
    config, app = make_env(tmp_path)
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as client:
        token = app.state.access_token
        client.headers.update({"X-App": "1", "Origin": BASE, "X-Access-Token": token})
        bare = TestClient(app, base_url=BASE, raise_server_exceptions=False)
        yield Env(config, app, client, bare, token)


@pytest.fixture
def client(env):
    return env.client


def add_job(services, n=1, **overrides):
    base = dict(
        merge_into=None, posting_id=None, origin="match", company=f"Example Corp {n}", company_key=f"corp{n}",
        role="Data Engineer", role_key="data engineer", location="Dubai", city_key="dubai", work_mode="hybrid",
        url=f"https://example.com/jobs/{n}", url_keys=[f"example.com/jobs/{n}"],
        source=JobSourceRef(source_id=1, label="Example board", url=f"https://example.com/jobs/{n}"),
    )
    base.update(overrides)
    return services.jobs.create_or_merge(JobUpsert(**base)).job_id


NOW = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean_redaction_registry():
    from jhp.core.redaction import forget_all_secrets
    forget_all_secrets()
    yield
    forget_all_secrets()
