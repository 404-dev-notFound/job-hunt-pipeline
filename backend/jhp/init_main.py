"""One-shot `init` service: create the master key and the scanner token once, then exit.

WP0 stub with the real file rules; WP1 owns this file from Wave 1.
Files are created with O_EXCL (never overwritten) and mode 0400. An existing
file with the wrong size or a group/world-readable mode is refused, not repaired.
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


def _write_once(path: Path, data: bytes) -> bool:
    """Create `path` with `data` and mode 0400. Returns False if it already existed (any file type)."""
    if os.path.lexists(path):
        return False
    try:
        # O_BINARY (Windows only) stops newline translation from changing the key bytes.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags, 0o400)
    except FileExistsError:
        return False
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.chmod(path, 0o400)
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
