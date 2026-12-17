"""Request-driven file access and response headers of the dashboard must stay inside their sandbox."""

import os
import sys
from pathlib import Path

import pytest

from dashboard.sandbox import content_type_for, header_value, safe_join


@pytest.fixture()
def base(tmp_path):
    root = tmp_path / "applications"
    (root / "JOB-0001_acme").mkdir(parents=True)
    (root / "JOB-0001_acme" / "cv.pdf").write_bytes(b"%PDF-1.4")
    (root / "top.txt").write_text("ok", encoding="utf-8")
    (tmp_path / "secret.db").write_text("secret", encoding="utf-8")
    return root


def test_safe_join_returns_files_inside_root(base):
    assert safe_join(base, "JOB-0001_acme/cv.pdf") == Path(os.path.realpath(base / "JOB-0001_acme" / "cv.pdf"))
    assert safe_join(base, "top.txt") == Path(os.path.realpath(base / "top.txt"))
    assert safe_join(base, "JOB-0001_acme%2Fcv.pdf") is not None  # one level of percent-decoding, as before


@pytest.mark.parametrize("rel", [
    "../secret.db",
    "..%2fsecret.db",
    "..%2Fsecret.db",
    "%2e%2e/secret.db",
    "%2E%2E%2Fsecret.db",
    "JOB-0001_acme/../../secret.db",
    "..\\secret.db",
    "..%5csecret.db",
    "/etc/passwd",
    "%2fetc%2fpasswd",
    "C:/Windows/win.ini",
    "C:%5cWindows%5cwin.ini",
    "c:secret.db",
    "//server/share/x",
    "top.txt%00.pdf",
    "top.txt\x00",
    "top.txt%0d%0aX: 1",
    "",
    ".",
    "JOB-0001_acme",
    "JOB-0001_acme/",
    "missing.pdf",
    "NUL",
])
def test_safe_join_rejects_escapes_and_non_files(base, rel):
    assert safe_join(base, rel) is None


def _link_directory(link, target):
    """Make `link` point at the directory `target`: a symlink, or a junction on Windows without symlink rights."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        if sys.platform != "win32":
            pytest.skip(f"cannot create a symlink on this system: {exc}")
        import _winapi  # a directory junction needs no extra privilege on Windows
        _winapi.CreateJunction(str(target), str(link))


def test_safe_join_rejects_symlink_escape(base, tmp_path):
    link = base / "link.db"
    try:
        os.symlink(tmp_path / "secret.db", link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a symlink on this system: {exc}")
    assert safe_join(base, "link.db") is None


def test_safe_join_rejects_directory_symlink_escape(base, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.pdf").write_bytes(b"x")
    _link_directory(base / "dirlink", outside)
    assert (base / "dirlink" / "x.pdf").is_file()
    assert safe_join(base, "dirlink/x.pdf") is None


def test_safe_join_rejects_root_itself_and_sibling_prefix(base, tmp_path):
    sibling = tmp_path / "applications-evil"
    sibling.mkdir()
    (sibling / "x.pdf").write_bytes(b"x")
    assert safe_join(base, "../applications-evil/x.pdf") is None
    assert safe_join(base, "%2e") is None


def test_safe_join_rejects_directory_link_to_sibling_sharing_the_root_prefix(base, tmp_path):
    # `applications-evil` starts with the root's real path but is not inside it: only the
    # separator-terminated prefix check in safe_join tells them apart once the link is resolved.
    sibling = tmp_path / "applications-evil"
    sibling.mkdir()
    (sibling / "x.pdf").write_bytes(b"x")
    _link_directory(base / "j", sibling)
    assert (base / "j" / "x.pdf").is_file()
    assert safe_join(base, "j/x.pdf") is None


@pytest.mark.parametrize("value", ["a\r\nSet-Cookie: x=1", "a\nb", "a\rb", "a\x00b"])
def test_header_value_rejects_line_breaks_and_nul(value):
    with pytest.raises(ValueError):
        header_value(value)


def test_header_value_passes_plain_values():
    assert header_value("text/html; charset=utf-8") == "text/html; charset=utf-8"
    assert header_value(42) == "42"


@pytest.mark.parametrize(("name", "expected"), [
    ("index.html", "text/html; charset=utf-8"),
    ("app.js", "text/javascript; charset=utf-8"),
    ("styles.css", "text/css; charset=utf-8"),
    ("cv.pdf", "application/pdf"),
    ("CV.PDF", "application/pdf"),
    ("answers.md", "text/markdown; charset=utf-8"),
    ("notes.txt", "text/plain; charset=utf-8"),
    ("photo.png", "image/png"),
    ("archive.bin", "application/octet-stream"),
    ("noext", "application/octet-stream"),
    ("data:text/html\r\nX-Evil: 1,x", "application/octet-stream"),
    ("evil.pdf\r\nX-Evil: 1", "application/octet-stream"),
])
def test_content_type_comes_from_a_fixed_table(name, expected):
    assert content_type_for(name) == expected
