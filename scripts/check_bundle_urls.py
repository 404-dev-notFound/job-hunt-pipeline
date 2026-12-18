"""Fail when the built UI bundle references third-party URLs (LFD 6.1: the UI calls no third parties).

Scans every text asset under the build directory (default frontend/dist) for
absolute http(s) or protocol-relative URLs. Allowed: the app's own loopback
origins and XML namespace identifiers, which browsers never fetch.

Usage: python scripts/check_bundle_urls.py [DIST_DIR]     exit 0 clean, 1 on any hit or missing build
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

URL = re.compile(r"""(?:https?:)?//[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^\s"'`<>)]*|https?://(?:127\.0\.0\.1|localhost)[^\s"'`<>)]*""")
TEXT_SUFFIXES = {".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt", ".webmanifest", ".map"}
ALLOWED_PREFIXES = (
    "http://127.0.0.1:8765",
    "http://localhost:8765",
    "http://www.w3.org/",
    "https://www.w3.org/",
)


def find_hits(dist: Path) -> list[str]:
    hits = []
    for path in sorted(Path(dist).rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in URL.finditer(text):
            url = match.group(0)
            if not url.startswith(ALLOWED_PREFIXES):
                hits.append(f"{path.relative_to(dist).as_posix()}: {url[:120]}")
    return hits


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dist = Path(args[0]) if args else Path("frontend") / "dist"
    if not dist.is_dir():
        sys.stderr.write(f"bundle-urls: build directory {dist} not found (run the frontend build first)\n")
        return 1
    hits = find_hits(dist)
    for hit in hits:
        sys.stderr.write(f"bundle-urls: third-party URL in bundle: {hit}\n")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
