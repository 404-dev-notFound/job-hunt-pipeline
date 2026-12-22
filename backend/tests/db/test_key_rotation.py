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
