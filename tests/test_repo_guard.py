import subprocess
import sys
from pathlib import Path

import pytest

import repo_guard

SCRIPT = Path(repo_guard.__file__).resolve()


def touch(root: Path, rel: str, content: str = "") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_forbidden_flags_xlsx_pdf_env_db_and_data_dir(tmp_path):
    for rel in ("a.xlsx", "b.xls", "docs/c.pdf", "d.db", "e.sqlite", ".env", ".env.local"):
        touch(tmp_path, rel)
    touch(tmp_path, "data/notes.txt", "x")
    touch(tmp_path, "src/ok.py", "x")
    touch(tmp_path, "README.md", "x")

    found = repo_guard.forbidden_paths(tmp_path)

    assert set(found) == {
        "a.xlsx", "b.xls", "docs/c.pdf", "d.db", "e.sqlite", ".env", ".env.local", "data",
    }


def test_forbidden_flags_uppercase_suffix(tmp_path):
    touch(tmp_path, "REPORT.PDF")

    assert repo_guard.forbidden_paths(tmp_path) == ["REPORT.PDF"]


def test_forbidden_ignores_dot_git(tmp_path):
    touch(tmp_path, ".git/config.pdf")
    touch(tmp_path, ".git/data/x")
    touch(tmp_path, "ok.txt")

    assert repo_guard.forbidden_paths(tmp_path) == []


def test_pii_hit_in_contents_reports_line(tmp_path):
    touch(tmp_path, "notes.txt", "clean line\nhello Jane Doe here\n")

    hits = repo_guard.denylist_hits(tmp_path, ["jane doe"])

    assert hits == [("notes.txt", 2, "jane doe")]


def test_pii_is_case_insensitive_and_whole_word(tmp_path):
    touch(tmp_path, "a.txt", "JANE\nJanet\n")

    hits = repo_guard.denylist_hits(tmp_path, ["jane"])

    assert hits == [("a.txt", 1, "jane")]


def test_pii_hit_in_filename_reports_line_zero(tmp_path):
    touch(tmp_path, "jane_doe_cv.txt", "nothing here")

    hits = repo_guard.denylist_hits(tmp_path, ["jane_doe"])

    assert hits == [("jane_doe_cv.txt", 0, "jane_doe")]


def test_pii_hit_in_directory_name_reports_line_zero(tmp_path):
    touch(tmp_path, "jane-doe/readme.txt", "nothing here")

    hits = repo_guard.denylist_hits(tmp_path, ["jane-doe"])

    assert ("jane-doe", 0, "jane-doe") in hits


def test_pii_term_with_regex_chars_is_literal(tmp_path):
    touch(tmp_path, "lit.txt", "a.b+c\n")
    touch(tmp_path, "nolit.txt", "aXbbc\n")

    hits = repo_guard.denylist_hits(tmp_path, ["a.b+c"])

    assert hits == [("lit.txt", 1, "a.b+c")]


def test_pii_binary_file_does_not_crash(tmp_path):
    (tmp_path / "jane.bin").write_bytes(bytes(range(256)) * 8 + b"\xff\xfe\x00jane\x00")
    touch(tmp_path, "ok.txt", "fine")

    hits = repo_guard.denylist_hits(tmp_path, ["jane"])

    assert ("jane.bin", 0, "jane") in hits
    assert any(path == "jane.bin" and line > 0 for path, line, _ in hits)


def test_pii_exclude_glob_skips_file(tmp_path):
    touch(tmp_path, "LICENSE", "Copyright Jane Doe\n")
    touch(tmp_path, "other.txt", "Jane Doe\n")

    hits = repo_guard.denylist_hits(tmp_path, ["jane doe"], exclude=["LICENSE"])

    assert hits == [("other.txt", 1, "jane doe")]


def test_pii_skips_dot_git(tmp_path):
    touch(tmp_path, ".git/config", "jane\n")

    assert repo_guard.denylist_hits(tmp_path, ["jane"]) == []


def test_load_denylist_missing_file_raises(tmp_path):
    with pytest.raises(ValueError):
        repo_guard.load_denylist(tmp_path / "nope.txt")


def test_load_denylist_empty_raises(tmp_path):
    path = touch(tmp_path, "deny.txt", "\n# only a comment\n   \n")

    with pytest.raises(ValueError):
        repo_guard.load_denylist(path)


def test_load_denylist_strips_and_skips_comments(tmp_path):
    path = touch(tmp_path, "deny.txt", "# c\n  alpha  \n\nbeta\n")

    assert repo_guard.load_denylist(path) == ["alpha", "beta"]


def test_cli_pii_exits_1_on_hit_and_on_missing_denylist(tmp_path):
    repo = tmp_path / "repo"
    touch(repo, "x.txt", "secret-name\n")
    deny = touch(tmp_path, "deny.txt", "secret-name\n")

    hit = run_cli("pii", "--denylist", str(deny), str(repo))
    missing = run_cli("pii", "--denylist", str(tmp_path / "absent.txt"), str(repo))

    assert hit.returncode == 1
    assert "x.txt" in hit.stdout
    assert missing.returncode == 1


def test_cli_pii_exits_0_when_clean(tmp_path):
    repo = tmp_path / "repo"
    touch(repo, "x.txt", "nothing\n")
    deny = touch(tmp_path, "deny.txt", "secret-name\n")

    result = run_cli("pii", "--denylist", str(deny), str(repo))

    assert result.returncode == 0
    assert result.stdout == ""


def test_cli_pii_exclude_option(tmp_path):
    repo = tmp_path / "repo"
    touch(repo, "LICENSE", "secret-name\n")
    deny = touch(tmp_path, "deny.txt", "secret-name\n")

    result = run_cli("pii", "--denylist", str(deny), "--exclude", "LICENSE", str(repo))

    assert result.returncode == 0


def test_cli_forbidden_exit_codes(tmp_path):
    dirty = tmp_path / "dirty"
    clean = tmp_path / "clean"
    touch(dirty, "a.xlsx")
    touch(clean, "a.txt")

    assert run_cli("forbidden", str(dirty)).returncode == 1
    assert "a.xlsx" in run_cli("forbidden", str(dirty)).stdout
    assert run_cli("forbidden", str(clean)).returncode == 0


def test_pii_skips_dot_git_file_used_by_worktrees(tmp_path):
    touch(tmp_path, ".git", "gitdir: /home/jane/repo/.git/worktrees/x\n")

    assert repo_guard.denylist_hits(tmp_path, ["jane"]) == []
    assert repo_guard.forbidden_paths(tmp_path) == []


def test_load_denylist_strips_utf8_bom(tmp_path):
    path = tmp_path / "deny.txt"
    path.write_bytes(b"\xef\xbb\xbfjane doe\nother\n")

    assert repo_guard.load_denylist(path) == ["jane doe", "other"]


def test_bom_denylist_still_catches_first_term(tmp_path):
    repo = tmp_path / "repo"
    touch(repo, "x.txt", "Jane Doe\n")
    deny = tmp_path / "deny.txt"
    deny.write_bytes(b"\xef\xbb\xbfjane doe\n")

    assert run_cli("pii", "--denylist", str(deny), str(repo)).returncode == 1


def _walk_failing(monkeypatch):
    def fake_walk(top, topdown=True, onerror=None, followlinks=False):
        if onerror is not None:
            onerror(PermissionError(13, "Permission denied", str(top)))
        return iter(())

    monkeypatch.setattr(repo_guard.os, "walk", fake_walk)


def test_denylist_hits_raises_on_walk_error(tmp_path, monkeypatch):
    _walk_failing(monkeypatch)

    with pytest.raises(OSError):
        repo_guard.denylist_hits(tmp_path, ["jane"])


def test_forbidden_paths_raises_on_walk_error(tmp_path, monkeypatch):
    _walk_failing(monkeypatch)

    with pytest.raises(OSError):
        repo_guard.forbidden_paths(tmp_path)


def test_main_exits_1_on_walk_error(tmp_path, monkeypatch, capsys):
    deny = touch(tmp_path, "deny.txt", "jane\n")
    _walk_failing(monkeypatch)

    assert repo_guard.main(["pii", "--denylist", str(deny), str(tmp_path)]) == 1
    assert repo_guard.main(["forbidden", str(tmp_path)]) == 1
    assert "error" in capsys.readouterr().out
