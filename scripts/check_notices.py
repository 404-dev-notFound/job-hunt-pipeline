"""Attribution check (port plan 6.4 item 5):

(a) every file whose header says "Portions derived from" is listed in NOTICE or docs/ATTRIBUTION.md;
(b) every third_party/<name>/ directory ships a LICENSE file and is named in NOTICE.

Usage: python scripts/check_notices.py [ROOT]     exit 0 clean, 1 on any problem
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HEADER_MARKER = "Portions derived from"
HEADER_LINES = 12
SKIP_DIRS = frozenset({".git", "node_modules", "dist", "__pycache__", ".pytest_cache", ".ruff_cache", "workspace"})
SELF = ("scripts/check_notices.py", "scripts/check_trademark.py", "tests/test_checks.py")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def derived_files(root: Path) -> list[str]:
    """Files carrying the derived-from header, outside third_party/ (which holds upstream licence texts)."""
    found = []
    for current, dirs, files in os.walk(root):
        top_level = Path(current) == Path(root)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (top_level and d == "third_party"))
        for name in sorted(files):
            path = Path(current) / name
            rel = path.relative_to(root).as_posix()
            if rel in SELF:
                continue
            if any(HEADER_MARKER in line for line in _read(path).splitlines()[:HEADER_LINES]):
                found.append(rel)
    return found


def problems(root: Path) -> list[str]:
    root = Path(root)
    listing = _read(root / "NOTICE") + "\n" + _read(root / "docs" / "ATTRIBUTION.md")
    found = [f"{rel}: derived file not listed in NOTICE or docs/ATTRIBUTION.md"
             for rel in derived_files(root) if rel not in listing]
    third_party = root / "third_party"
    if third_party.is_dir():
        for entry in sorted(third_party.iterdir()):
            if not entry.is_dir():
                continue
            if not (entry / "LICENSE").is_file():
                found.append(f"third_party/{entry.name}: missing LICENSE")
            if entry.name not in _read(root / "NOTICE"):
                found.append(f"third_party/{entry.name}: not named in NOTICE")
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    found = problems(Path(args[0]) if args else Path("."))
    for line in found:
        sys.stderr.write(f"notices: {line}\n")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
