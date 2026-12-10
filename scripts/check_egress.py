"""Fail when the api package can make outbound network calls (LFD 2.2: api has no outbound code path).

Parses every module under backend/jhp/api/ and rejects imports of HTTP/network
clients and of SDKs that call third parties. Only scanner and worker may reach
the network, and they are separate containers.

Usage: python scripts/check_egress.py [ROOT]     exit 0 clean, 1 on any hit
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

API_PACKAGE = Path("backend") / "jhp" / "api"
FORBIDDEN = (
    "aiohttp", "anthropic", "feedparser", "ftplib", "google", "http.client", "httpx", "imaplib", "poplib",
    "requests", "smtplib", "socket", "ssl", "telnetlib", "urllib.request", "urllib3", "websocket", "websockets",
)


def _forbidden(module: str) -> bool:
    return any(module == name or module.startswith(name + ".") for name in FORBIDDEN)


def _imports(tree: ast.AST) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.lineno, node.module))
            found += [(node.lineno, f"{node.module}.{alias.name}") for alias in node.names]
        elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "__import__" and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                found.append((node.lineno, first.value))
    return found


def find_hits(root: Path) -> list[str]:
    package = Path(root) / API_PACKAGE
    hits = []
    for path in sorted(package.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for line, module in _imports(tree):
            if _forbidden(module):
                hits.append(f"{rel}:{line}: imports {module}")
        if "importlib" in path.read_text(encoding="utf-8") and rel != "backend/jhp/api/app.py":
            hits.append(f"{rel}: dynamic imports are reserved for app.py router discovery")
    return hits


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else Path(".")
    if not (root / API_PACKAGE).is_dir():
        sys.stderr.write(f"egress: {API_PACKAGE.as_posix()} not found under {root}\n")
        return 1
    hits = find_hits(root)
    for hit in hits:
        sys.stderr.write(f"egress: {hit}\n")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
