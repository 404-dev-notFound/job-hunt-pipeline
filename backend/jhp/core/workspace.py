"""Workspace directory handling (JHP_WORKSPACE_DIR, bind mount ./workspace).

The services run as uid 10001. A bind mount keeps the host owner, so on Linux a workspace owned by
another uid is not writable by the worker. `inspect_workspace` reports that plainly instead of failing
later with a bare "permission denied"; the worker calls `ensure_workspace`, the api (read-only mount)
only inspects.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SERVICE_UID = 10001
SUBDIRS = ("cv", "applications")


class WorkspaceError(RuntimeError):
    """The workspace is missing or not usable by this service; the message says how to fix it."""


@dataclass(frozen=True)
class WorkspaceStatus:
    exists: bool
    readable: bool
    writable: bool
    owner_uid: int | None
    hint: str | None


def inspect_workspace(path: Path) -> WorkspaceStatus:
    if not path.is_dir():
        return WorkspaceStatus(False, False, False, None, f"workspace {path} does not exist: run `make workspace`")
    owner = path.stat().st_uid if os.name == "posix" else None
    readable, writable = os.access(path, os.R_OK | os.X_OK), os.access(path, os.W_OK | os.X_OK)
    hint = None
    if not writable and owner is not None and owner != os.getuid():
        hint = (f"workspace is owned by uid {owner} but the service runs as uid {os.getuid()}; "
                f"run `sudo chown -R {SERVICE_UID}:{SERVICE_UID} workspace` (or `chmod -R a+rwX workspace`)")
    elif not writable:
        hint = "workspace is not writable by this service"
    return WorkspaceStatus(True, readable, writable, owner, hint)


def ensure_workspace(path: Path) -> WorkspaceStatus:
    """Create cv/ and applications/ (worker only). Raises WorkspaceError with the fix when it cannot."""
    status = inspect_workspace(path)
    if not status.exists or not status.writable:
        raise WorkspaceError(status.hint or "workspace is not usable")
    for name in SUBDIRS:
        (path / name).mkdir(mode=0o750, exist_ok=True)
    return status
