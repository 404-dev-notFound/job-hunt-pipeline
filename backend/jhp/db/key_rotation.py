"""Rotate master.key without ever being able to lose a secret, whatever instant the process dies.

Order (each step is durable before the next begins):
  1. write `master.key.new` (fsync file, fsync directory)       crash here: DB still opens with the old key
  2. re-wrap every secret in ONE database transaction            crash here: DB opens with the new key only
  3. atomically rename `master.key.new` over `master.key`        crash here: same as after step 2
`recover_pending_rotation` looks at which key the database's key-check value opens with and finishes (rename) or
discards (delete .new) accordingly; `rotate_master_key_on_disk` always runs it first, so a rerun heals any crash.
Needs write access to the secrets directory (init-time context): the services mount master.key read-only.
"""
from __future__ import annotations

import logging
import os
import secrets
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Engine

from contracts.env import MASTER_KEY_BYTES
from jhp.core import crypto
from jhp.db.secret_store import DbSecretStore, KeyMismatchError

log = logging.getLogger("jhp.key_rotation")
NEW_SUFFIX = ".new"
STEPS = ("key_written", "db_rotated", "renamed")


def _new_path(key_path: Path) -> Path:
    return key_path.with_name(key_path.name + NEW_SUFFIX)


def _write_durably(path: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o400 if os.name == "posix" else 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    _fsync_dir(path.parent)


def _fsync_dir(directory: Path) -> None:
    if os.name != "posix":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def recover_pending_rotation(engine: Engine, key_path: Path) -> str:
    """Returns 'none', 'completed' (renamed .new into place) or 'discarded' (database never switched)."""
    pending = _new_path(key_path)
    if not pending.exists():
        return "none"
    new_key = crypto.load_master_key(pending)
    if DbSecretStore(engine, new_key).keycheck_matches():
        os.replace(pending, key_path)
        _fsync_dir(key_path.parent)
        return "completed"
    if DbSecretStore(engine, crypto.load_master_key(key_path)).keycheck_matches():
        pending.unlink()
        return "discarded"
    raise KeyMismatchError("neither master.key nor master.key.new opens the database")


def resolve_master_key(engine: Engine, key_path: Path, current: bytes) -> bytes:
    """The key to start with, healing an interrupted rotation so it can never brick start.

    Normal case (no `master.key.new` visible): `current` is returned untouched. With a pending file the database decides
    which key is right: recovery renames or discards it when the directory is writable; on a read-only mount the
    new key is used from memory when the database already switched to it. A pending file that opens nothing raises.
    """
    pending = _new_path(key_path)
    if not pending.exists():
        return current
    try:
        recover_pending_rotation(engine, key_path)
        return crypto.load_master_key(key_path)
    except OSError:
        log.warning("master.key.new is pending and the secrets directory is read-only: finish with "
                    "`python -m jhp.db.key_rotation recover` from a context that can write it")
        new_key = crypto.load_master_key(pending)
        return new_key if DbSecretStore(engine, new_key).keycheck_matches() else current


def rotate_master_key_on_disk(engine: Engine, key_path: Path, after_step: Callable[[str], None] = lambda step: None) -> int:
    """Rotate master.key and re-wrap the database. `after_step` is a test seam that can simulate a crash."""
    recover_pending_rotation(engine, key_path)
    old_key = crypto.load_master_key(key_path)
    store = DbSecretStore(engine, old_key)
    store.ensure_keycheck()
    new_key = secrets.token_bytes(MASTER_KEY_BYTES)
    pending = _new_path(key_path)
    _write_durably(pending, new_key)
    after_step("key_written")
    version = store.rotate_master_key(new_key)
    after_step("db_rotated")
    os.replace(pending, key_path)
    _fsync_dir(key_path.parent)
    after_step("renamed")
    return version


def main(argv: list[str] | None = None) -> int:
    """`python -m jhp.db.key_rotation recover`: finish or discard an interrupted rotation (needs a writable secrets dir)."""
    import sys

    from jhp.core.config import load_config
    from jhp.db.engine import create_db_engine

    args = list(sys.argv[1:] if argv is None else argv)
    if args != ["recover"]:
        sys.stderr.write("usage: python -m jhp.db.key_rotation recover\n")
        return 2
    config = load_config()
    engine = create_db_engine(config.db_path)
    try:
        sys.stdout.write(f"rotation: {recover_pending_rotation(engine, config.master_key_file)}\n")
    except (OSError, crypto.CryptoError, KeyMismatchError) as exc:
        sys.stderr.write(f"rotation: {type(exc).__name__}: {exc}\n")
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
