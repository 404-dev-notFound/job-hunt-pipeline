"""Repo guard: fail CI when personal data or forbidden file types are present.

Usage:
    python scripts/repo_guard.py forbidden [ROOT]
    python scripts/repo_guard.py pii --denylist FILE [--exclude PATTERN ...] [ROOT]

Exit status is 0 when clean and 1 on any hit or error. The PII report never
prints the matched term, because CI logs of a public repo are public.
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path

FORBIDDEN_SUFFIXES = (".xlsx", ".xls", ".pdf", ".db", ".sqlite")
FORBIDDEN_NAMES = (".env*",)
FORBIDDEN_DIR_NAMES = ("data",)
SKIP_DIRS = frozenset({".git"})  # a directory, or a file in git worktrees


def _raise(error: OSError) -> None:
    """os.walk swallows errors by default; fail closed instead."""
    raise error


def _walk(root: Path):
    """Yield (relative POSIX path, is_dir) for every entry under root, skipping .git."""
    for current, dirs, files in os.walk(root, onerror=_raise):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        base = Path(current)
        for name in dirs:
            yield (base / name).relative_to(root).as_posix(), True
        for name in sorted(f for f in files if f not in SKIP_DIRS):
            yield (base / name).relative_to(root).as_posix(), False


def _is_forbidden(rel: str, is_dir: bool) -> bool:
    name = rel.rsplit("/", 1)[-1]
    if is_dir:
        return name.lower() in FORBIDDEN_DIR_NAMES
    if name.lower().endswith(FORBIDDEN_SUFFIXES):
        return True
    return any(fnmatch.fnmatch(name.lower(), pattern) for pattern in FORBIDDEN_NAMES)


def forbidden_paths(root: Path) -> list[str]:
    """Return repo-relative POSIX paths of forbidden files and directories."""
    root = Path(root)
    found: list[str] = []
    for current, dirs, files in os.walk(root, onerror=_raise):
        base = Path(current)
        kept = []
        for name in sorted(dirs):
            if name in SKIP_DIRS:
                continue
            rel = (base / name).relative_to(root).as_posix()
            if _is_forbidden(rel, True):
                found.append(rel)  # flag the directory once, do not descend
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(f for f in files if f not in SKIP_DIRS):
            rel = (base / name).relative_to(root).as_posix()
            if _is_forbidden(rel, False):
                found.append(rel)
    return sorted(found)


def load_denylist(path: Path) -> list[str]:
    """Return the terms of a denylist file; raise ValueError if unusable or empty."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"cannot read denylist: {exc.strerror or exc}") from exc
    terms = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not terms:
        raise ValueError("denylist contains no terms")
    return terms


def _term_pattern(term: str) -> re.Pattern[str]:
    # Whole-word match where "_" counts as a separator, so "jane_doe" is found in
    # "jane_doe_cv.txt". Lookarounds (not \b) keep terms with non-word edges working.
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)


def _is_excluded(rel: str, exclude: Sequence[str]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(name, pat) for pat in exclude)


def denylist_hits(
    root: Path, terms: list[str], exclude: Sequence[str] = ()
) -> list[tuple[str, int, str]]:
    """Return (relative_path, line_number, term); line 0 means the path matched."""
    root = Path(root)
    patterns = [(term, _term_pattern(term)) for term in terms]
    hits: list[tuple[str, int, str]] = []
    for rel, is_dir in _walk(root):
        if _is_excluded(rel, exclude):
            continue
        hits.extend((rel, 0, term) for term, pat in patterns if pat.search(rel))
        if is_dir:
            continue
        text = (root / rel).read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), start=1):
            hits.extend((rel, number, term) for term, pat in patterns if pat.search(line))
    return hits


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    forbidden = sub.add_parser("forbidden", help="flag forbidden file types")
    forbidden.add_argument("root", nargs="?", default=".")
    pii = sub.add_parser("pii", help="flag personal data from a denylist")
    pii.add_argument("--denylist", required=True)
    pii.add_argument("--exclude", action="append", default=[], metavar="PATTERN")
    pii.add_argument("root", nargs="?", default=".")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"error: root is not a directory: {root}")
        return 1
    if args.command == "forbidden":
        try:
            paths = forbidden_paths(root)
        except OSError as exc:
            print(f"error: {exc}")
            return 1
        for rel in paths:
            print(f"{rel}: forbidden file type")
        return 1 if paths else 0
    try:
        terms = load_denylist(Path(args.denylist))
        hits = denylist_hits(root, terms, args.exclude)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}")
        return 1
    for rel, line, _term in hits:
        print(f"{rel}:{line}: denylist match")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
