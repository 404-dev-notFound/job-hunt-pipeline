"""One-shot `init` service: create the master key and the scanner token once, then exit.

WP0 stub with the real file rules; WP1 owns this file from Wave 1.
Files are written atomically and durably (temp file, fsync, hard link, directory
fsync), never overwritten, mode 0400. An existing file with the wrong size or a
group/world-readable mode is refused, not repaired.

Note for WP1: store a key-check value (e.g. HMAC of a constant under a key derived
from master.key) in the database, so a lost jhp_secrets volume with a surviving
jhp_data volume is detected at start instead of silently minting a new key.
"""
from __future__ import annotations

import os
import secrets
import stat
import sys
from pathlib import Path

MASTER_KEY_BYTES = 32
SCANNER_TOKEN_BYTES = 32
DEFAULT_SECRETS_DIR = "/run/jhp-secrets"
CREATED_MESSAGE = "init: created missing secret files\n"
PRESENT_MESSAGE = "init: secrets already present\n"


class InitError(RuntimeError):
    """The secrets directory is in a state init refuses to touch."""


# O_BINARY (Windows only) stops newline translation from changing the key bytes.
_CREATE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)


def _write_all(fd: int, data: bytes) -> None:
    """os.write may write fewer bytes than asked; loop until everything is written."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _fsync_dir(directory: Path) -> None:
    """Persist the new directory entry (POSIX; Windows has no directory fsync)."""
    if os.name != "posix":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_once(path: Path, data: bytes) -> bool:
    """Atomically create `path` with `data` and mode 0400; never overwrite.

    The bytes go to a private temporary file that is fsynced, then hard-linked to the
    final name (link fails if the name exists, so there is no clobbering and no
    half-written key under the final name), then the directory is fsynced.
    Returns False if `path` already existed (any file type).
    """
    if os.path.lexists(path):
        return False
    temp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    # 0400 from creation on POSIX; on Windows 0400 sets the read-only attribute and the temp
    # name could then not be unlinked (the mode check does not apply there).
    fd = os.open(temp, _CREATE_FLAGS, 0o400 if os.name == "posix" else 0o600)
    try:
        try:
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(temp, path)
        except FileExistsError:
            return False
    finally:
        os.unlink(temp)
    _fsync_dir(path.parent)
    return True


def _check_existing(path: Path, size: int) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise InitError(f"{path.name} is not a regular file")
    if info.st_size != size:
        raise InitError(f"{path.name} has an unexpected size")
    if os.name == "posix" and info.st_mode & 0o077:
        raise InitError(f"{path.name} is readable by group or others")


def ensure_secrets(secrets_dir: Path) -> list[str]:
    """Create master.key and scanner.token if absent. Returns the names created (never their contents)."""
    secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    created = []
    key = secrets_dir / "master.key"
    if _write_once(key, secrets.token_bytes(MASTER_KEY_BYTES)):
        created.append(key.name)
    _check_existing(key, MASTER_KEY_BYTES)
    token = secrets_dir / "scanner.token"
    if _write_once(token, secrets.token_hex(SCANNER_TOKEN_BYTES).encode("ascii")):
        created.append(token.name)
    _check_existing(token, SCANNER_TOKEN_BYTES * 2)
    return created


def main() -> int:
    secrets_dir = Path(os.environ.get("JHP_SECRETS_DIR", DEFAULT_SECRETS_DIR))
    try:
        created = ensure_secrets(secrets_dir)
    except (InitError, OSError) as exc:
        sys.stderr.write(f"init: refusing to continue: {exc}\n")
        return 1
    # Fixed messages only: nothing derived from the secret files reaches the log.
    sys.stdout.write(CREATED_MESSAGE if created else PRESENT_MESSAGE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
