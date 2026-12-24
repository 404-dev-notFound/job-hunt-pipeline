import pytest
from fastapi.testclient import TestClient

from tests.api_core.conftest import BASE, make_env


@pytest.fixture
def real_app(tmp_path):
    """The real application exactly as `uvicorn jhp.api.app:app` builds it, lifespan running."""
    config, app = make_env(tmp_path)
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as client:
        yield app, client, config


@pytest.fixture
def worker_env(tmp_path):
    """A migrated database opened the way the api does, plus the worker's wiring over the same engine and key."""
    from jhp import init_main
    from jhp.core.config import load_config
    from jhp.db.bootstrap import open_services
    from jhp.wiring import wire_worker

    secrets_dir = tmp_path / "secrets"
    init_main.ensure_secrets(secrets_dir)
    (tmp_path / "workspace" / "applications").mkdir(parents=True)
    config = load_config({
        "JHP_DATA_DIR": str(tmp_path / "data"), "JHP_SECRETS_DIR": str(secrets_dir),
        "JHP_WORKSPACE_DIR": str(tmp_path / "workspace"), "JHP_ENV": "test",
    })
    services = open_services(config)
    wired = wire_worker(services.engine, config)
    yield services, wired
    from jhp.onboarding import deps
    from jhp.worker.handlers import ai
    ai.configure(None)
    deps.configure(None)
    deps.configure_llm(None)
    services.close()
