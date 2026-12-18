
import pytest
from fastapi.testclient import TestClient

from jhp import access_main, init_main
from jhp.api.app import create_app
from jhp.core import crypto
from jhp.core.config import load_config
from jhp.db.secret_store import KeyMismatchError
from tests.api_core.conftest import BASE, make_env


def test_app_refuses_to_start_without_master_key(tmp_path):
    config = load_config({"JHP_DATA_DIR": str(tmp_path / "d"), "JHP_SECRETS_DIR": str(tmp_path / "s")})
    with pytest.raises(crypto.MasterKeyError, match="init"):
        with TestClient(create_app(config), base_url=BASE):
            pass


def test_lost_secrets_volume_with_surviving_data_is_detected(tmp_path):
    config, app = make_env(tmp_path)
    with TestClient(app, base_url=BASE):
        pass  # first start writes the key-check
    config.master_key_file.chmod(0o600)
    config.master_key_file.unlink()
    init_main.ensure_secrets(config.secrets_dir)  # a fresh volume: init mints a different key
    with pytest.raises(KeyMismatchError, match="jhp_secrets"):
        with TestClient(create_app(config), base_url=BASE):
            pass


def test_restart_with_the_same_key_works_and_token_is_stable(tmp_path):
    config, app = make_env(tmp_path)
    with TestClient(app, base_url=BASE):
        first = app.state.access_token
    with TestClient(create_app(config), base_url=BASE) as second:
        assert second.app.state.access_token == first
    assert app.state.access_token is None  # cleared on shutdown


def test_services_are_closed_and_data_dir_private(tmp_path):
    config, app = make_env(tmp_path)
    with TestClient(app, base_url=BASE):
        assert config.db_path.exists()
        assert (config.data_dir.stat().st_mode & 0o077 == 0) or not hasattr(__import__("os"), "getuid")


def test_access_main_prints_a_fragment_link_for_the_key(tmp_path, monkeypatch, capsys):
    config, _ = make_env(tmp_path)
    monkeypatch.setenv("JHP_SECRETS_DIR", str(config.secrets_dir))
    monkeypatch.delenv("JHP_MASTER_KEY_FILE", raising=False)
    assert access_main.main() == 0
    out = capsys.readouterr().out.strip()
    token = crypto.access_token(crypto.load_master_key(config.master_key_file))
    assert out == f"http://127.0.0.1:8765/#access={token}"


def test_access_main_fails_without_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JHP_SECRETS_DIR", str(tmp_path / "empty"))
    assert access_main.main() == 1
    assert "init" in capsys.readouterr().err
