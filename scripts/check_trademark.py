"""Fail when the upstream project name appears outside the allowed places (port plan 6.2).

The career-ops trademark policy allows attribution ("based on", "fork of") but not
the name in the product, package names, UI strings or the scanner user agent.

Usage: python scripts/check_trademark.py [ROOT]     exit 0 clean, 1 on any hit
"""
from __future__ import annotations

import fnmatch
import os
import re
import sys
from pathlib import Path

PATTERN = re.compile(r"career[\s_-]?ops", re.IGNORECASE)
HEADER_LINES = 12  # a derived file may name its upstream in its attribution header
HEADER_MARKER = "Portions derived from"
SKIP_DIRS = frozenset({".git", "node_modules", "dist", "__pycache__", ".pytest_cache", ".ruff_cache", "workspace"})

ALLOWED = (
    "NOTICE",
    "README.md",  # acknowledgement line
    "docs/ATTRIBUTION.md",
    "docs/superpowers/*",
    "docs/2026-12-08-public-repo-security-design.md",
    "third_party/*",
    "scanner/vendor/*",
    "scripts/check_trademark.py",
    "tests/test_checks.py",
    "tests/test_repo_files.py",  # asserts the README credit
)

# Legacy modules that import the old career-ops tracker format; deleted by WP11 (plan B3).
LEGACY = (
    "backend/dashboard/workbook_api.py",
    "backend/excel_io.py",
    "backend/master_tracker.py",
    "backend/store.py",
    "backend/tests/test_cli.py",
    "backend/tests/test_dashboard_api.py",
    "backend/tests/test_excel_io.py",
    "backend/tests/test_store.py",
)


# Exact identifiers that name the upstream data format being imported (nominative use, contract A2
# job_scores.scorer). Only these tokens are exempt, in any file; the bare name still fails.
ALLOWED_TOKENS = ("import_career_ops",)


def _strip_allowed_tokens(line: str) -> str:
    for token in ALLOWED_TOKENS:
        line = line.replace(token, "")
    return line


def _allowed(rel: str) -> bool:
    return rel in LEGACY or any(fnmatch.fnmatch(rel, pattern) for pattern in ALLOWED)


def _iter_files(root: Path):
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            path = Path(current) / name
            yield path, path.relative_to(root).as_posix()


def find_hits(root: Path) -> list[str]:
    hits = []
    for path, rel in _iter_files(Path(root)):
        if _allowed(rel):
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        derived = any(HEADER_MARKER in line for line in lines[:HEADER_LINES])
        for number, line in enumerate(lines, start=1):
            if PATTERN.search(_strip_allowed_tokens(line)) and not (derived and number <= HEADER_LINES):
                hits.append(f"{rel}:{number}")
    if PATTERN.search(Path(root).resolve().name):
        hits.append("<repository directory name>")
    return hits


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else Path(".")
    hits = find_hits(root)
    for hit in hits:
        sys.stderr.write(f"trademark: upstream name outside the allow-list: {hit}\n")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
