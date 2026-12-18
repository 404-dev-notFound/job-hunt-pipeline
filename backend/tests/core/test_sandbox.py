import os

import pytest

from jhp.core import sandbox

SECRET = b"MASTER-KEY-BYTES-MUST-NOT-LEAK!!"


def _symlink(target, link, is_dir=False):
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")


def _read(opened):
    return b"".join(opened.read_chunks())


@pytest.fixture
def tree(tmp_path):
    outside = tmp_path / "secrets"
    outside.mkdir()
    (outside / "master.key").write_bytes(SECRET)
    root = tmp_path / "workspace"
    (root / "applications" / "J-0001").mkdir(parents=True)
    (root / "applications" / "J-0001" / "cv.tex").write_bytes(b"hello")
    return tmp_path, root, outside


def test_reads_a_regular_file(tree):
    _, root, _ = tree
    opened = sandbox.open_contained(root, "applications/J-0001/cv.tex")
    assert opened.size == 5 and opened.name == "cv.tex"
    assert _read(opened) == b"hello"


@pytest.mark.parametrize("rel", [
    "../secrets/master.key", "applications/../../secrets/master.key", "/etc/passwd", "a//b", "./a", "",
    "a\\b", "C:/x", "a\x00b", "applications/J-0001/", "..",
])
def test_rejects_non_plain_paths(tree, rel):
    _, root, _ = tree
    with pytest.raises(sandbox.SandboxError):
        sandbox.open_contained(root, rel)


def test_missing_file_and_directory(tree):
    _, root, _ = tree
    for rel in ("nope.txt", "applications", "applications/J-0001"):
        with pytest.raises(sandbox.SandboxError):
            sandbox.open_contained(root, rel)


def test_symlink_file_escape_refused(tree):
    _, root, outside = tree
    _symlink(outside / "master.key", root / "applications" / "J-0001" / "leak.tex")
    with pytest.raises(sandbox.SandboxError):
        sandbox.open_contained(root, "applications/J-0001/leak.tex")


def test_symlink_directory_escape_refused(tree):
    _, root, outside = tree
    _symlink(outside, root / "applications" / "J-0002", is_dir=True)
    with pytest.raises(sandbox.SandboxError):
        sandbox.open_contained(root, "applications/J-0002/master.key")


def test_symlink_inside_root_is_still_refused(tree):
    _, root, _ = tree
    _symlink(root / "applications" / "J-0001" / "cv.tex", root / "alias.tex")
    with pytest.raises(sandbox.SandboxError):
        sandbox.open_contained(root, "alias.tex")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX fifo")
def test_fifo_does_not_hang(tree):
    _, root, _ = tree
    os.mkfifo(root / "pipe")
    with pytest.raises(sandbox.SandboxError):
        sandbox.open_contained(root, "pipe")


def test_safe_download_name():
    assert sandbox.safe_download_name('a"b\r\nc/../d.pdf') == "a_b__c_.._d.pdf"
    assert sandbox.safe_download_name("...") == "download"
    assert len(sandbox.safe_download_name("x" * 400)) == 150


def test_clean_relative_decodes_percent_escapes_only_when_asked():
    with pytest.raises(sandbox.SandboxError):
        sandbox.clean_relative("a%2F..%2Fb", decode=True)
    assert sandbox.clean_relative("a%2Fb") == ["a%2Fb"]
