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
