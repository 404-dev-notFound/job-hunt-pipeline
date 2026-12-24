import pytest

from jhp.core.config import ConfigError, load_config


def test_defaults_follow_contract():
    config = load_config({})
    assert str(config.data_dir).replace("\\", "/") == "/var/lib/jhp"
    assert config.public_origin == "http://127.0.0.1:8765"
    assert config.allowed_hosts == ("127.0.0.1:8765", "localhost:8765")
    assert config.allowed_origins == ("http://127.0.0.1:8765", "http://localhost:8765")
    assert config.extension_origin is None  # fail closed: only compose supplies the shipped extension id
    assert config.env == "prod" and config.log_level == "info"
    assert config.master_key_file.name == "master.key"


def test_extension_origin_from_valid_id():
    config = load_config({"JHP_EXTENSION_ID": "abcdefghijklmnopabcdefghijklmnop"})
    assert config.extension_origin == "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


@pytest.mark.parametrize("env", [
    {"JHP_EXTENSION_ID": "short"},
    {"JHP_EXTENSION_ID": "ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"},
    {"JHP_LOG_LEVEL": "chatty"},
    {"JHP_ENV": "staging"},
    {"JHP_PUBLIC_ORIGIN": "https://evil.example"},
    {"JHP_PUBLIC_ORIGIN": "http://0.0.0.0:8765"},
])
def test_invalid_values_refused(env):
    with pytest.raises(ConfigError):
        load_config(env)


def test_key_file_follows_secrets_dir(tmp_path):
    config = load_config({"JHP_SECRETS_DIR": str(tmp_path)})
    assert config.master_key_file == tmp_path / "master.key"
    explicit = load_config({"JHP_SECRETS_DIR": str(tmp_path), "JHP_MASTER_KEY_FILE": str(tmp_path / "x.key")})
    assert explicit.master_key_file.name == "x.key"


def test_unset_and_empty_extension_id_both_refuse_every_extension_origin_fail_closed():
    """The contract default is empty; only compose.yaml supplies the shipped id (tests/test_compose_policy.py)."""
    assert load_config({}).extension_origin is None
    assert load_config({"JHP_EXTENSION_ID": ""}).extension_origin is None
    assert load_config({"JHP_EXTENSION_ID": "  "}).extension_origin is None
    shipped = "hogeicidbjdfgomkbbgefmkfeedfdpdn"
    assert load_config({"JHP_EXTENSION_ID": shipped}).extension_origin == f"chrome-extension://{shipped}"
