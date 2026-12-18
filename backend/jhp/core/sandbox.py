"""Serve files below a root without ever following a symlink out of it.

Derived from the dashboard's `_safe_child` / `safe_join` guards, hardened for a root that another
container (the worker) can write: a planted symlink must not expose master.key or any other file.

POSIX: the path is walked one component at a time with `openat` semantics (`dir_fd`) and
O_NOFOLLOW on every component, so a symlink anywhere in the path (not only the last component) is
refused and there is no check-then-open race. The final file is opened O_NONBLOCK (a FIFO planted
by the worker cannot hang the api) and must be a regular file.
Other platforms (development only; the containers are Linux): realpath containment plus a regular
file check.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

# Characters that never appear in a stored relative path: NUL, backslash, drive/stream colon, controls.
_FORBIDDEN = frozenset({"\\", ":"} | {chr(code) for code in range(32)} | {"\x7f"})
CHUNK = 64 * 1024
_HAS_DIR_FD = os.open in getattr(os, "supports_dir_fd", set()) and hasattr(os, "O_NOFOLLOW")


class SandboxError(Exception):
    """The path is not a plain file strictly inside the root."""


@dataclass
class OpenedFile:
    fd: int
    size: int
    name: str

    def read_chunks(self):
        """Yield the file in chunks and close the descriptor when done (also on early exit)."""
        try:
            while True:
                chunk = os.read(self.fd, CHUNK)
                if not chunk:
                    return
                yield chunk
        finally:
            self.close()

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


def clean_relative(rel: str, decode: bool = False) -> list[str]:
    """Split a stored/URL relative path into segments; raise SandboxError unless it is plain."""
    text = unquote(rel) if decode else rel
    if not text or text.startswith("/") or any(ch in _FORBIDDEN for ch in text):
        raise SandboxError("not a plain relative path")
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise SandboxError("not a plain relative path")
    return parts


def open_contained(root: Path, rel: str) -> OpenedFile:
    """Open `rel` below `root` for reading, refusing symlinks and anything that is not a regular file."""
    parts = clean_relative(rel)
    try:
        return _open_posix(root, parts) if _HAS_DIR_FD else _open_portable(root, parts)
    except SandboxError:
        raise
    except OSError as exc:  # ELOOP (symlink), ENOENT, ENOTDIR, EACCES...: all indistinguishable to the caller
        raise SandboxError("file not available") from exc


def _open_posix(root: Path, parts: list[str]) -> OpenedFile:
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    current = os.open(root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
    try:
        for part in parts[:-1]:
            nxt = os.open(part, dir_flags, dir_fd=current)
            os.close(current)
            current = nxt
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0), dir_fd=current)
    finally:
        os.close(current)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise SandboxError("not a regular file")
    except BaseException:
        os.close(fd)
        raise
    return OpenedFile(fd, info.st_size, parts[-1])


def _open_portable(root: Path, parts: list[str]) -> OpenedFile:
    real_root = os.path.realpath(root)
    prefix = real_root if real_root.endswith(os.sep) else real_root + os.sep
    candidate = os.path.realpath(os.path.join(real_root, *parts))
    if not candidate.startswith(prefix) or not os.path.isfile(candidate):
        raise SandboxError("file not available")
    fd = os.open(candidate, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise SandboxError("not a regular file")
    return OpenedFile(fd, info.st_size, parts[-1])


def safe_download_name(name: str) -> str:
    """A file name safe for a Content-Disposition header: no separators, controls or quotes."""
    cleaned = "".join(ch if (ch.isalnum() or ch in "._- ") else "_" for ch in name).strip(" .")
    return cleaned[:150] or "download"
