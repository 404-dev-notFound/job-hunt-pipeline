import os
import pytest

from jhp import init_main
from jhp.core import crypto
from jhp.db.key_rotation import STEPS, recover_pending_rotation, rotate_master_key_on_disk
from jhp.db.secret_store import DbSecretStore, KeyMismatchError

VALUES = {"ai:anthropic": "sk-ant-api03-ROTATIONVALUE-aaaa", "apollo": "apollo-rotation-value-bbbb"}


class Crash(Exception):
    pass


@pytest.fixture
def setup(engine, tmp_path):
    init_main.ensure_secrets(tmp_path / "keys")
    key_path = tmp_path / "keys" / "master.key"
    store = DbSecretStore(engine, crypto.load_master_key(key_path))
    store.ensure_keycheck()
    for name, value in VALUES.items():
        store.put(name, value)
    store.rotate_access_token()
    return key_path


def _assert_nothing_lost(engine, key_path):
    store = DbSecretStore(engine, crypto.load_master_key(key_path))
    store.ensure_keycheck()
    assert {n: store.get(n) for n in VALUES} == VALUES
    assert store.access_generation() == 2
    assert not key_path.with_name("master.key.new").exists()


def test_rotation_in_the_right_order_rotates_everything(engine, setup):
    before = setup.read_bytes()
    assert rotate_master_key_on_disk(engine, setup) == 2
    assert setup.read_bytes() != before
    _assert_nothing_lost(engine, setup)


@pytest.mark.parametrize("crash_after", STEPS)
def test_crash_after_each_step_loses_no_secret_and_a_rerun_heals(engine, setup, crash_after):
    def crash(step):
        if step == crash_after:
            raise Crash(step)

    with pytest.raises(Crash):
        rotate_master_key_on_disk(engine, setup, crash)
    # Whichever key file is in place, the database must open with it (after recovery) and hold every secret.
    outcome = recover_pending_rotation(engine, setup)
    assert outcome == {"key_written": "discarded", "db_rotated": "completed", "renamed": "none"}[crash_after]
    _assert_nothing_lost(engine, setup)
    rotate_master_key_on_disk(engine, setup)  # and a normal rotation still works afterwards
    _assert_nothing_lost(engine, setup)


def test_crash_between_steps_leaves_a_state_where_one_of_the_two_keys_opens_the_database(engine, setup):
    old = crypto.load_master_key(setup)

    def crash(step):
        if step == "db_rotated":
            raise Crash(step)

    with pytest.raises(Crash):
        rotate_master_key_on_disk(engine, setup, crash)
    new = crypto.load_master_key(setup.with_name("master.key.new"))
    assert not DbSecretStore(engine, old).keycheck_matches()
    assert DbSecretStore(engine, new).keycheck_matches()
    assert DbSecretStore(engine, new).get("apollo") == VALUES["apollo"]


def test_rerun_recovers_before_rotating_again(engine, setup):
    def crash(step):
        if step == "db_rotated":
            raise Crash(step)

    with pytest.raises(Crash):
        rotate_master_key_on_disk(engine, setup, crash)
    assert rotate_master_key_on_disk(engine, setup) == 3
    store = DbSecretStore(engine, crypto.load_master_key(setup))
    assert store.get("ai:anthropic") == VALUES["ai:anthropic"]


def test_unrelated_new_file_is_discarded_not_adopted(engine, setup):
    import secrets as pysecrets
    pending = setup.with_name("master.key.new")
    pending.write_bytes(pysecrets.token_bytes(32))
    pending.chmod(0o400 if os.name == "posix" else 0o600)
    wrong = DbSecretStore(engine, pysecrets.token_bytes(32))
    assert not wrong.keycheck_matches()
    # the old key still opens the database, so the stray file is discarded rather than adopted
    assert recover_pending_rotation(engine, setup) == "discarded"
    with pytest.raises(KeyMismatchError):
        DbSecretStore(engine, pysecrets.token_bytes(32)).ensure_keycheck()


# ------------------------------------------------------------------ startup heals an interrupted rotation

def _config(tmp_path, key_path):
    from jhp.core.config import load_config
    return load_config({"JHP_DATA_DIR": str(tmp_path / "data"), "JHP_SECRETS_DIR": str(key_path.parent),
                        "JHP_WORKSPACE_DIR": str(tmp_path / "ws"), "JHP_ENV": "test"})


def _crash_at(engine, key_path, step):
    def crash(name):
        if name == step:
            raise Crash(name)

    with pytest.raises(Crash):
        rotate_master_key_on_disk(engine, key_path, crash)


def _start_and_check(config):
    from jhp.db.bootstrap import open_services
    services = open_services(config)
    try:
        assert {n: services.secrets.get(n) for n in VALUES} == VALUES
    finally:
        services.close()


@pytest.fixture
def started(tmp_path):
    """A real data dir whose database was created by open_services, with secrets stored, ready to be rotated."""
    from jhp.db.bootstrap import open_services
    init_main.ensure_secrets(tmp_path / "keys")
    config = _config(tmp_path, tmp_path / "keys" / "master.key")
    services = open_services(config)
    for name, value in VALUES.items():
        services.secrets.put(name, value)
    services.close()
    from jhp.db.engine import create_db_engine
    return config, create_db_engine(config.db_path)


@pytest.mark.parametrize("step", STEPS)
def test_startup_after_a_crash_at_each_step_opens_the_database_and_cleans_up(started, step):
    config, engine = started
    _crash_at(engine, config.master_key_file, step)
    engine.dispose()
    _start_and_check(config)
    assert not config.master_key_file.with_name("master.key.new").exists()
    _start_and_check(config)  # and again: the healed state is stable


def test_startup_on_a_read_only_secrets_dir_uses_the_new_key_from_memory(started, monkeypatch):
    config, engine = started
    _crash_at(engine, config.master_key_file, "db_rotated")
    engine.dispose()
    import os as _os

    def denied(*args, **kwargs):
        raise PermissionError("read-only file system")

    monkeypatch.setattr(_os, "replace", denied)
    _start_and_check(config)
    assert config.master_key_file.with_name("master.key.new").exists()  # nothing was changed on the read-only mount


def test_startup_discards_a_stray_new_file_when_the_database_never_switched(started):
    config, engine = started
    _crash_at(engine, config.master_key_file, "key_written")
    engine.dispose()
    _start_and_check(config)
    assert not config.master_key_file.with_name("master.key.new").exists()


def test_recover_cli(started, monkeypatch, capsys):
    from jhp.db import key_rotation
    config, engine = started
    _crash_at(engine, config.master_key_file, "db_rotated")
    engine.dispose()
    monkeypatch.setenv("JHP_DATA_DIR", str(config.data_dir))
    monkeypatch.setenv("JHP_SECRETS_DIR", str(config.secrets_dir))
    assert key_rotation.main(["recover"]) == 0
    assert capsys.readouterr().out.strip() == "rotation: completed"
    assert key_rotation.main(["recover"]) == 0 and capsys.readouterr().out.strip() == "rotation: none"
    assert key_rotation.main(["nonsense"]) == 2
    _start_and_check(config)
