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
    assert outcome == {"temp_written": "none", "key_written": "discarded", "db_rotated": "completed", "db_durable": "completed",
                       "renamed": "none"}[crash_after]
    assert not list(setup.parent.glob("*.tmp")) and not list(setup.parent.glob(".*.tmp"))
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
def test_startup_after_a_crash_at_each_step_opens_the_database(started, step):
    config, engine = started
    _crash_at(engine, config.master_key_file, step)
    engine.dispose()
    _start_and_check(config)
    # Only a crash before the database switched leaves the unused .new behind: start-up never deletes one.
    assert config.master_key_file.with_name("master.key.new").exists() == (step == "key_written")
    _start_and_check(config)  # and again: the state is stable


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


def test_startup_never_deletes_a_pending_new_key(started):
    """A rotation may be running in another process: its new key exists only in this file."""
    config, engine = started
    _crash_at(engine, config.master_key_file, "key_written")
    pending = config.master_key_file.with_name("master.key.new")
    before = pending.read_bytes()
    _start_and_check(config)
    assert pending.read_bytes() == before
    assert recover_pending_rotation(engine, config.master_key_file) == "discarded"  # the explicit command cleans up
    engine.dispose()


@pytest.mark.parametrize("step", STEPS)
def test_a_service_starting_in_the_middle_of_a_rotation_never_breaks_it(started, step):
    from jhp.db.bootstrap import open_services
    config, engine = started
    seen = []

    def start_now(name):
        if name == step:
            services = open_services(config)
            seen.append({n: services.secrets.get(n) for n in VALUES})
            services.close()

    assert rotate_master_key_on_disk(engine, config.master_key_file, start_now) == 2
    assert seen == [VALUES]
    assert not config.master_key_file.with_name("master.key.new").exists()
    engine.dispose()
    _start_and_check(config)


def test_two_rotations_or_a_recovery_cannot_overlap(engine, setup):
    from jhp.db.key_rotation import RotationBusyError
    refused = []

    def interfere(step):
        for attempt in (recover_pending_rotation, rotate_master_key_on_disk):
            with pytest.raises(RotationBusyError):
                attempt(engine, setup)
            refused.append(step)

    rotate_master_key_on_disk(engine, setup, interfere)
    assert refused == [s for s in STEPS for _ in range(2)]
    _assert_nothing_lost(engine, setup)


KILLED = """
import os, sys
from pathlib import Path
from jhp.db.engine import create_db_engine
from jhp.db.key_rotation import rotate_master_key_on_disk
db, key, step = sys.argv[1:]
rotate_master_key_on_disk(create_db_engine(db), Path(key), lambda name: os._exit(9) if name == step else None)
"""


@pytest.mark.parametrize("step", STEPS)
def test_a_killed_rotation_process_loses_nothing(started, step):
    """A real process death (no cleanup handlers run, the lock is released by the operating system)."""
    import subprocess
    import sys
    from pathlib import Path
    config, engine = started
    engine.dispose()
    died = subprocess.run([sys.executable, "-c", KILLED, str(config.db_path), str(config.master_key_file), step],
                          cwd=Path(__file__).resolve().parents[2], timeout=60)
    assert died.returncode == 9
    _start_and_check(config)
    recover_pending_rotation(engine, config.master_key_file)
    assert sorted(p.name for p in config.secrets_dir.iterdir()) == ["master.key", "master.key.lock", "scanner.token"]
    assert rotate_master_key_on_disk(engine, config.master_key_file) == (2 if step in ("temp_written", "key_written") else 3)
    engine.dispose()
    _start_and_check(config)


@pytest.mark.parametrize("size", [0, 7, 31, 33])
def test_a_malformed_new_file_never_blocks_start_or_recovery(started, size):
    config, engine = started
    pending = config.master_key_file.with_name("master.key.new")
    pending.write_bytes(b"x" * size)
    _start_and_check(config)
    assert pending.exists()
    assert recover_pending_rotation(engine, config.master_key_file) == "discarded"
    assert not pending.exists()
    engine.dispose()


def test_when_neither_key_opens_the_database_nothing_is_deleted_and_the_message_does_not_suggest_a_wipe(started, monkeypatch):
    import secrets as pysecrets

    from jhp.db import key_rotation
    from jhp.db.bootstrap import open_services
    monkeypatch.setattr(key_rotation, "RESOLVE_WAIT_S", 0)
    config, engine = started
    files = {config.master_key_file: pysecrets.token_bytes(32), config.master_key_file.with_name("master.key.new"): pysecrets.token_bytes(32)}
    for path, data in files.items():
        path.unlink(missing_ok=True)
        path.write_bytes(data)
        path.chmod(0o400 if os.name == "posix" else 0o600)
    with pytest.raises(KeyMismatchError) as start:
        open_services(config)
    assert "down -v" not in str(start.value) and "Keep both files" in str(start.value)
    with pytest.raises(KeyMismatchError):
        recover_pending_rotation(engine, config.master_key_file)
    assert {path: path.read_bytes() for path in files} == files
    engine.dispose()


def test_a_starter_that_read_the_old_key_just_before_the_rename_still_gets_the_new_one(engine, setup):
    from jhp.db.key_rotation import resolve_master_key
    old = crypto.load_master_key(setup)
    rotate_master_key_on_disk(engine, setup)
    assert resolve_master_key(engine, setup, old) == crypto.load_master_key(setup) != old


def test_the_old_key_is_not_overwritten_while_the_database_cannot_be_flushed(engine, setup, monkeypatch):
    from jhp.db import key_rotation
    old = setup.read_bytes()

    def busy(_engine):
        raise key_rotation.RotationBusyError("busy")

    with monkeypatch.context() as patched:
        patched.setattr(key_rotation, "_flush_database", busy)
        with pytest.raises(key_rotation.RotationBusyError):
            rotate_master_key_on_disk(engine, setup)
        with pytest.raises(key_rotation.RotationBusyError):
            recover_pending_rotation(engine, setup)
        assert setup.read_bytes() == old and setup.with_name("master.key.new").exists()
    assert recover_pending_rotation(engine, setup) == "completed"
    _assert_nothing_lost(engine, setup)


def test_a_reader_on_an_old_snapshot_makes_the_flush_report_busy(engine, setup):
    from jhp.db.engine import read_connection
    from jhp.db.key_rotation import RotationBusyError, _flush_database
    _flush_database(engine)
    raw = engine.raw_connection()
    raw.driver_connection.execute("PRAGMA busy_timeout=10")
    raw.close()
    with read_connection(engine) as conn:
        conn.exec_driver_sql("SELECT COUNT(*) FROM secrets").scalar()
        DbSecretStore(engine, crypto.load_master_key(setup)).put("apollo", VALUES["apollo"])
        with pytest.raises(RotationBusyError):
            _flush_database(engine)
    _flush_database(engine)


def test_a_process_still_holding_the_old_key_cannot_store_a_value_nobody_can_open(engine, setup):
    stale = DbSecretStore(engine, crypto.load_master_key(setup))
    rotate_master_key_on_disk(engine, setup)
    for write in (lambda: stale.put("apollo", "typed-after-the-rotation"), stale.reset_keycheck, lambda: stale.set_access_generation(7)):
        with pytest.raises(KeyMismatchError, match="restart"):
            write()
    _assert_nothing_lost(engine, setup)


def test_the_worker_wiring_uses_the_new_key_after_an_interrupted_rotation(started):
    from jhp.onboarding import deps
    from jhp.wiring import wire_worker
    from jhp.worker.handlers import ai, cv
    config, engine = started
    _crash_at(engine, config.master_key_file, "db_rotated")
    parser_factory = cv._factory
    try:
        assert wire_worker(engine, config).secrets.get("apollo") == VALUES["apollo"]
    finally:
        ai.configure(None)
        deps.configure(None)
        deps.configure_llm(None)
        cv.configure(parser_factory)
        engine.dispose()


def test_the_login_link_after_a_healed_rotation_is_valid(started, monkeypatch, capsys):
    from jhp import access_main
    from jhp.db.bootstrap import open_services
    config, engine = started
    _crash_at(engine, config.master_key_file, "db_rotated")
    engine.dispose()
    for name, value in (("JHP_DATA_DIR", config.data_dir), ("JHP_SECRETS_DIR", config.secrets_dir), ("JHP_WORKSPACE_DIR", config.workspace_dir)):
        monkeypatch.setenv(name, str(value))
    for args in ([], ["--rotate"]):
        assert access_main.main(args) == 0
        printed = capsys.readouterr().out.strip().rsplit("#access=", 1)[1]
        services = open_services(config)
        assert printed == services.access_token
        services.close()


def test_nothing_in_the_product_can_start_a_rotation():
    """No route, CLI, task or script calls it. Adding a caller needs a container that has the database and a writable
    secrets directory, and every other service stopped: decide that on purpose, then change this test."""
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    callers = []
    for path in [*(root / "backend" / "jhp").rglob("*.py"), *(root / "scripts").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = getattr(node, "attr", None) or getattr(node, "id", None) or getattr(node, "name", None)
            if name in ("rotate_master_key_on_disk", "rotate_master_key") and not isinstance(node, ast.FunctionDef):
                callers.append((path.name, name))
    assert callers == [("key_rotation.py", "rotate_master_key")]  # the module's own database step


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
