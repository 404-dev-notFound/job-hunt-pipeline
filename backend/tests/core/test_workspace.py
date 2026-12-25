import os

import pytest

from jhp.core import workspace


def test_missing_workspace_is_reported(tmp_path):
    status = workspace.inspect_workspace(tmp_path / "nope")
    assert not status.exists and "make workspace" in status.hint
    with pytest.raises(workspace.WorkspaceError):
        workspace.ensure_workspace(tmp_path / "nope")


def test_ensure_creates_subdirs(tmp_path):
    status = workspace.ensure_workspace(tmp_path)
    assert status.writable and status.hint is None
    assert {p.name for p in tmp_path.iterdir()} == {"cv", "applications"}
    workspace.ensure_workspace(tmp_path)  # idempotent


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a non-root POSIX user")
def test_unwritable_workspace_hint(tmp_path):
    tmp_path.chmod(0o500)
    try:
        status = workspace.inspect_workspace(tmp_path)
        assert status.readable and not status.writable and status.hint
        with pytest.raises(workspace.WorkspaceError):
            workspace.ensure_workspace(tmp_path)
    finally:
        tmp_path.chmod(0o700)


# The api mounts the workspace read-only on purpose, so "I cannot write" says nothing there: the folder's own
# permissions decide whether the worker (same uid) can. Docker Desktop shows bind mounts as root-owned and mode 777.
@pytest.mark.parametrize(("owner", "mode", "read_only_mount", "writable", "expected"), [
    (0, 0o777, True, False, None),            # Docker Desktop, api
    (0, 0o777, False, True, None),            # Docker Desktop, worker
    (10001, 0o750, True, False, None),        # Linux after the documented chown, api
    (1000, 0o755, True, False, "chown"),      # Linux without it: still reported, also by the api
    (1000, 0o755, False, False, "chown"),
    (0, 0o777, False, False, "chown"),        # not a read-only mount and still refused: report what the kernel says
    (10001, 0o550, True, False, "not writable"),
    (10001, 0o750, False, False, "not writable"),
])
def test_hint_is_only_given_for_a_folder_the_worker_cannot_write(owner, mode, read_only_mount, writable, expected):
    hint = workspace.write_hint(owner, mode, uid=10001, writable=writable, read_only_mount=read_only_mount)
    assert hint is None if expected is None else expected in hint
