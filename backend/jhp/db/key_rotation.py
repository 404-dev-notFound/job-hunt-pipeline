"""Rotate master.key without ever being able to lose a secret, whatever instant the process dies.

Order (each step is durable before the next begins), all of it under an exclusive lock (`master.key.lock`):
  1. write a private temporary file, fsync it                    crash here: a stray temp file, nothing else changed
  2. rename it to `master.key.new`, fsync the directory          crash here: DB still opens with the old key
  3. re-wrap every secret in ONE database transaction            crash here: DB opens with the new key only
  4. checkpoint the WAL, so the switch survives a power cut      crash here: same as after step 3
  5. atomically rename `master.key.new` over `master.key`        crash here: finished
So `master.key.new` is always a complete key, and `master.key` or `master.key.new` always opens the database.

Who may touch the files:
  * `recover_pending_rotation` (also the first act of every rotation) holds the lock, looks at which key the database's
    key-check value opens with, and finishes (rename) or discards (delete .new) accordingly.
  * Service start (`resolve_master_key`) NEVER deletes anything: a rotation may be running right now, and its new key
    exists only in that file. It may finish a rename, and only if it gets the lock.
A process that still holds the old key after a rotation cannot write (DbSecretStore refuses): restart every service.

Nothing in the product starts a rotation: there is no route and no CLI for it (pinned by a test), because no shipped
container has both a writable secrets directory and the database. `recover` only heals.
"""
from __future__ import annotations

import logging
import os
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine

from contracts.env import MASTER_KEY_BYTES
from jhp.core import crypto
from jhp.db.secret_store import DbSecretStore, KeyMismatchError

log = logging.getLogger("jhp.key_rotation")
NEW_SUFFIX = ".new"
LOCK_SUFFIX = ".lock"
STEPS = ("temp_written", "key_written", "db_rotated", "db_durable", "renamed")
RESOLVE_ATTEMPTS = 20
RESOLVE_WAIT_S = 0.05
CHECKPOINT_ATTEMPTS = 3


class RotationBusyError(RuntimeError):
    """Another process is rotating or recovering the key, or the database could not be flushed; nothing was lost."""


def _sibling(key_path: Path, suffix: str) -> Path:
    return key_path.with_name(key_path.name + suffix)


def _new_path(key_path: Path) -> Path:
    return _sibling(key_path, NEW_SUFFIX)


def _try_lock(fd: int) -> None:
    """Exclusive, non-blocking, released by the OS when the process dies. Raises OSError when it is taken."""
    if os.name == "posix":
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


@contextmanager
def _rotation_lock(key_path: Path) -> Iterator[None]:
    """OSError when the directory is not writable, RotationBusyError when someone else holds the lock. The lock file
    stays: deleting it would let two processes lock two different files of the same name."""
    fd = os.open(_sibling(key_path, LOCK_SUFFIX), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            _try_lock(fd)
        except OSError as exc:
            raise RotationBusyError("a key rotation or recovery is already running") from exc
        yield
    finally:
        os.close(fd)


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


def _fsync_dir(directory: Path) -> None:
    if os.name != "posix":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _key_that_opens(engine: Engine, path: Path) -> bytes | None:
    """The key in `path` if it opens the database; None when it is missing, malformed (truncated) or another key."""
    try:
        key = crypto.load_master_key(path)
    except crypto.MasterKeyError:
        return None
    return key if DbSecretStore(engine, key).keycheck_matches() else None


def _flush_database(engine: Engine) -> None:
    """Copy the WAL into the database file and fsync both: the old key may be overwritten only after this."""
    raw = engine.raw_connection()
    try:
        for _ in range(CHECKPOINT_ATTEMPTS):
            busy, _log_frames, _done = raw.driver_connection.execute("PRAGMA wal_checkpoint(FULL)").fetchone()
            if not busy:
                return
    finally:
        raw.close()
    raise RotationBusyError("the database is busy; stop the services and run recover again")


def _promote(engine: Engine, key_path: Path) -> None:
    _flush_database(engine)
    os.replace(_new_path(key_path), key_path)
    _fsync_dir(key_path.parent)


def _recover_locked(engine: Engine, key_path: Path) -> str:
    for stray in key_path.parent.glob(f".{key_path.name}{NEW_SUFFIX}.*.tmp"):
        stray.unlink()  # never renamed to .new, so no database was ever switched to it
    pending = _new_path(key_path)
    if not os.path.lexists(pending):
        return "none"
    if _key_that_opens(engine, pending) is not None:
        _promote(engine, key_path)
        return "completed"
    if _key_that_opens(engine, key_path) is not None:
        pending.unlink()
        return "discarded"
    raise KeyMismatchError("neither master.key nor master.key.new opens the database; both files were kept")


def recover_pending_rotation(engine: Engine, key_path: Path) -> str:
    """Returns 'none', 'completed' (renamed .new into place) or 'discarded' (database never switched)."""
    with _rotation_lock(key_path):
        return _recover_locked(engine, key_path)


def _finish_if_possible(engine: Engine, key_path: Path) -> None:
    """Start-up only: rename a .new the database already uses. Anything that prevents it leaves the files as they are."""
    try:
        with _rotation_lock(key_path):
            if _key_that_opens(engine, _new_path(key_path)) is not None:
                _promote(engine, key_path)
    except (OSError, RotationBusyError):
        log.warning("master.key.new is in use but could not be renamed here (read-only directory or a rotation is "
                    "running): finish with `python -m jhp.db.key_rotation recover` from a context that can write it")


def resolve_master_key(engine: Engine, key_path: Path, current: bytes) -> bytes:
    """The key to start with: whichever of `current`, master.key and master.key.new opens the database.

    Never deletes a file. The files are read again for a moment before giving up, because a rotation may be between two
    steps. When none opens the database: KeyMismatchError if a rotation is pending (both files must be kept), else
    `current`, and the caller's key check reports the mismatch.
    """
    store = DbSecretStore(engine, current)
    if not store.has_keycheck() or store.keycheck_matches():
        return current
    pending = _new_path(key_path)
    for attempt in range(RESOLVE_ATTEMPTS):
        if attempt:
            time.sleep(RESOLVE_WAIT_S)
        new_key = _key_that_opens(engine, pending)
        if new_key is not None:
            _finish_if_possible(engine, key_path)
            return new_key
        key = _key_that_opens(engine, key_path)  # read after .new: a rename in between is seen here
        if key is not None:
            return key
        if not os.path.lexists(pending):
            return current
    raise KeyMismatchError("a key rotation is pending and neither master.key nor master.key.new opens the database. "
                           "Keep both files and the data volume.")


def rotate_master_key_on_disk(engine: Engine, key_path: Path, after_step: Callable[[str], None] = lambda step: None) -> int:
    """Rotate master.key and re-wrap the database. `after_step` is a test seam that can simulate a crash."""
    with _rotation_lock(key_path):
        _recover_locked(engine, key_path)
        store = DbSecretStore(engine, crypto.load_master_key(key_path))
        store.ensure_keycheck()
        new_key = secrets.token_bytes(MASTER_KEY_BYTES)
        pending = _new_path(key_path)
        temp = pending.with_name(f".{pending.name}.{secrets.token_hex(8)}.tmp")
        _write_durably(temp, new_key)
        after_step("temp_written")
        os.replace(temp, pending)
        _fsync_dir(pending.parent)
        after_step("key_written")
        version = store.rotate_master_key(new_key)
        after_step("db_rotated")
        _flush_database(engine)
        after_step("db_durable")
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
    except (OSError, crypto.CryptoError, KeyMismatchError, RotationBusyError) as exc:
        sys.stderr.write(f"rotation: {type(exc).__name__}: {exc}\n")
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
