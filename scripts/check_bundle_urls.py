"""Fail when the built UI bundle references third-party URLs (LFD 6.1: the UI calls no third parties).

Scans every text asset under the build directory (default frontend/dist) for absolute http(s) or
protocol-relative URLs. A URL passes only if it is

  * the app's own loopback origin (http://127.0.0.1:8765 or http://localhost:8765, exactly that origin), or
  * one of the fixed XML namespace identifiers browsers never fetch (xmlns for SVG, XLink, MathML, XML), or
  * covered by an entry of the exact-match allowlist scripts/bundle_url_allowlist.json.

Allowlist policy
----------------
Vendored libraries (React, React Router, Tailwind) carry URL *strings* the browser never fetches: error-message
links, doc links in warnings, a dummy base for `new URL(...)`, a licence banner. Each is listed individually,
one entry per occurrence shape, never per domain:

    {"url": "<the exact string this script reports>",      # full string, no wildcards, no bare host
     "context": "<regex>",                                  # the surrounding code, anchored to the URL
     "files": ["assets/index-*.js"],                        # optional fnmatch on the path under dist/
     "library": "<npm package name that ships the string>", # also decides when the entry can go stale
     "reason": "<one line: why the browser never fetches it>"}

An occurrence is allowed only when the URL string equals `url`, the file matches `files`, and `context`
matches a stretch of code that includes the URL and reaches at least MIN_CONTEXT_EXTRA characters beyond it.
So the same domain with another path, a lookalike host, the same string in other code, or in a first-party
chunk, still fails. `context` must not match the bare URL on its own (that would be a domain pass in disguise).

The script prints every entry it used. An entry whose `library` is declared in the app's package.json
(next to dist/) but that matched nothing is STALE and fails the run, so the list cannot rot; entries for
libraries the app does not declare are reported as dormant. A library upgrade that moves or rewords a string
therefore needs a reviewed allowlist edit.

To propose an entry: open a pull request that adds it with the exact string, the library and a reason, and run
the frontend build plus this script on it. The repository owner reviews every allowlist change. Never rewrite
bundle text, or add a suppression, to dodge this check.

Usage: python scripts/check_bundle_urls.py [--allowlist FILE] [DIST_DIR]
Exit 0 clean; 1 on an unlisted URL, a stale or invalid allowlist entry, or a missing build.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

URL = re.compile(r"""(?:https?:)?//[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^\s"'`<>)]*|https?://(?:127\.0\.0\.1|localhost)[^\s"'`<>)]*""")
TEXT_SUFFIXES = {".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt", ".webmanifest", ".map"}
ALLOWLIST_PATH = Path(__file__).with_name("bundle_url_allowlist.json")
ALLOWLIST_VERSION = 1
OWN_ORIGIN = re.compile(r"http://(?:127\.0\.0\.1|localhost):8765(?:[/?#].*)?")
NAMESPACE_URIS = frozenset({
    "http://www.w3.org/2000/svg",
    "http://www.w3.org/1999/xlink",
    "http://www.w3.org/1998/Math/MathML",
    "http://www.w3.org/XML/1998/namespace",
})
CONTEXT_WINDOW = 120  # characters read on each side of an occurrence
MIN_CONTEXT_EXTRA = 6  # a context must reach at least this far beyond the URL itself
MAX_FIELD_LEN = 300
REQUIRED_KEYS = frozenset({"url", "context", "library", "reason"})
ALLOWED_KEYS = REQUIRED_KEYS | {"files"}


class AllowlistError(ValueError):
    """The allowlist file or one of its entries is invalid."""


@dataclass(frozen=True)
class Entry:
    url: str
    context: re.Pattern[str]
    library: str
    reason: str
    files: tuple[str, ...] = ()

    def allows(self, rel: str, text: str, start: int, end: int) -> bool:
        if text[start:end] != self.url:
            return False
        if self.files and not any(fnmatch.fnmatchcase(rel, pattern) for pattern in self.files):
            return False
        lo, hi = max(0, start - CONTEXT_WINDOW), min(len(text), end + CONTEXT_WINDOW)
        window, near, far = text[lo:hi], start - lo, end - lo
        for pos in range(near + 1):
            found = self.context.match(window, pos)
            if found and found.end() >= far and found.end() - found.start() >= len(self.url) + MIN_CONTEXT_EXTRA:
                return True
        return False


@dataclass(frozen=True)
class ScanResult:
    hits: list[str]
    used: dict[int, int]


def _text_field(raw: dict, key: str, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AllowlistError(f"{where}: '{key}' must be a non-empty string")
    if len(value) > MAX_FIELD_LEN or "\n" in value or "\r" in value:
        raise AllowlistError(f"{where}: '{key}' must be one line of at most {MAX_FIELD_LEN} characters")
    return value


def _parse_url(raw: dict, where: str) -> str:
    url = _text_field(raw, "url", where)
    if "*" in url or not (url.startswith(("https://", "http://", "//")) and URL.fullmatch(url)):
        raise AllowlistError(f"{where}: 'url' must be the exact string this script reports (scheme included, "
                             "no wildcards), not a domain or pattern")
    return url


def _parse_context(raw: dict, url: str, where: str) -> re.Pattern[str]:
    source = _text_field(raw, "context", where)
    try:
        pattern = re.compile(source)
    except re.error as exc:
        raise AllowlistError(f"{where}: 'context' is not a valid regex ({exc})") from exc
    if pattern.search(url):
        raise AllowlistError(f"{where}: 'context' matches the bare URL; it must anchor on the code around it")
    return pattern


def _parse_files(raw: dict, where: str) -> tuple[str, ...]:
    files = raw.get("files", [])
    if not isinstance(files, list) or not all(isinstance(item, str) for item in files):
        raise AllowlistError(f"{where}: 'files' must be a list of path patterns")
    for item in files:
        has_name = re.search(r"[A-Za-z0-9]", item.rsplit(".", 1)[0]) is not None
        if item.startswith("/") or ".." in item.split("/") or not item.endswith(tuple(TEXT_SUFFIXES)) or not has_name:
            raise AllowlistError(f"{where}: 'files' pattern {item!r} must name a path under dist/ with a file suffix")
    return tuple(files)


def _parse_entry(raw: object, index: int) -> Entry:
    where = f"entry {index}"
    if not isinstance(raw, dict):
        raise AllowlistError(f"{where}: must be an object")
    keys = set(raw)
    if keys - ALLOWED_KEYS or REQUIRED_KEYS - keys:
        raise AllowlistError(f"{where}: keys must be {sorted(REQUIRED_KEYS)} plus optional 'files', got {sorted(keys)}")
    url = _parse_url(raw, where)
    return Entry(url=url, context=_parse_context(raw, url, where), library=_text_field(raw, "library", where),
                 reason=_text_field(raw, "reason", where), files=_parse_files(raw, where))


def load_allowlist(path: Path = ALLOWLIST_PATH) -> list[Entry]:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AllowlistError(f"cannot read {path}: {exc}") from exc
    if not isinstance(document, dict) or document.get("version") != ALLOWLIST_VERSION \
            or not isinstance(document.get("entries"), list):
        raise AllowlistError(f"{path}: expected an object with version {ALLOWLIST_VERSION} and an 'entries' list")
    entries = [_parse_entry(raw, index) for index, raw in enumerate(document["entries"])]
    seen = set()
    for entry in entries:
        key = (entry.url, entry.context.pattern, entry.files)
        if key in seen:
            raise AllowlistError(f"duplicate allowlist entry for {entry.url}")
        seen.add(key)
    return entries


def _builtin_allowed(url: str) -> bool:
    return url in NAMESPACE_URIS or OWN_ORIGIN.fullmatch(url) is not None


def scan(dist: Path, entries: list[Entry]) -> ScanResult:
    hits: list[str] = []
    used: dict[int, int] = {}
    for path in sorted(Path(dist).rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        rel = path.relative_to(dist).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in URL.finditer(text):
            url = match.group(0)
            if _builtin_allowed(url):
                continue
            index = next((i for i, entry in enumerate(entries) if entry.allows(rel, text, match.start(), match.end())), None)
            if index is None:
                hits.append(f"{rel}: {url[:120]}")
            else:
                used[index] = used.get(index, 0) + 1
    return ScanResult(hits, used)


def find_hits(dist: Path, entries: list[Entry] | None = None) -> list[str]:
    return scan(dist, load_allowlist() if entries is None else entries).hits


def declared_packages(dist: Path) -> set[str]:
    """npm packages declared by the app that owns `dist` (package.json next to it); empty when unreadable."""
    try:
        manifest = json.loads((Path(dist).resolve().parent / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(manifest, dict):
        return set()
    names: set[str] = set()
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        block = manifest.get(section)
        if isinstance(block, dict):
            names.update(block)
    return names


def _report_entries(entries: list[Entry], result: ScanResult, declared: set[str]) -> int:
    stale = 0
    for index, entry in enumerate(entries):
        label = f"{entry.url} [{entry.library}]"
        if index in result.used:
            sys.stdout.write(f"bundle-urls: allowlisted x{result.used[index]} {label}: {entry.reason}\n")
        elif entry.library in declared:
            stale += 1
            sys.stderr.write(f"bundle-urls: STALE allowlist entry, not found in the bundle: {label} "
                             "(remove it from scripts/bundle_url_allowlist.json)\n")
        else:
            sys.stdout.write(f"bundle-urls: dormant allowlist entry ({entry.library} is not a dependency of this app): {label}\n")
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail on third-party URLs in the built UI bundle.")
    parser.add_argument("dist", nargs="?", default=str(Path("frontend") / "dist"))
    parser.add_argument("--allowlist", default=str(ALLOWLIST_PATH))
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    dist = Path(args.dist)
    if not dist.is_dir():
        sys.stderr.write(f"bundle-urls: build directory {dist} not found (run the frontend build first)\n")
        return 1
    try:
        entries = load_allowlist(Path(args.allowlist))
    except AllowlistError as exc:
        sys.stderr.write(f"bundle-urls: invalid allowlist: {exc}\n")
        return 1
    result = scan(dist, entries)
    for hit in result.hits:
        sys.stderr.write(f"bundle-urls: third-party URL in bundle: {hit}\n")
    stale = _report_entries(entries, result, declared_packages(dist))
    return 1 if result.hits or stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
