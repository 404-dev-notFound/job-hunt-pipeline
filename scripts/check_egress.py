"""Fail when code reachable from the api package can make outbound network calls or spawn processes.

LFD 2.2: the api has no outbound code path. This is defence in depth next to the
network isolation in compose.yaml. Starting from every module under backend/jhp/api/,
the check follows first-party imports (`jhp.*`, `contracts.*`, relative imports)
transitively and rejects, in every module of that closure:

- imports of network clients, SDKs that call third parties, process and FFI modules;
- attribute uses such as `urllib.request.urlopen`, `os.system`, `asyncio.open_connection`,
  `loop.create_connection`, even when the parent module itself is allowed;
- dynamic imports (`__import__`, `importlib.import_module`) outside jhp/api/app.py,
  whose router discovery is limited to jhp/api/routers/ (already in the start set).

Usage: python scripts/check_egress.py [ROOT]     exit 0 clean, 1 on any hit
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

BACKEND = Path("backend")
API_PACKAGE = BACKEND / "jhp" / "api"
APP_MODULE = "jhp.api.app"
FIRST_PARTY = ("jhp", "contracts")

FORBIDDEN_MODULES = (
    "aiohttp", "anthropic", "asyncio.subprocess", "asyncssh", "ctypes", "feedparser", "ftplib", "google",
    "grpc", "http.client", "httpcore", "httpx", "imaplib", "multiprocessing", "paramiko", "poplib", "pty",
    "pycurl", "requests", "smtplib", "socket", "socketserver", "ssl", "subprocess", "telnetlib",
    "urllib.request", "urllib3", "websocket", "websockets", "xmlrpc.client",
)
# Attribute names that open connections or processes wherever they come from.
FORBIDDEN_ATTRIBUTES = frozenset({
    "open_connection", "open_unix_connection", "create_connection", "create_unix_connection",
    "create_datagram_endpoint", "sock_connect", "create_subprocess_exec", "create_subprocess_shell",
    "subprocess_exec", "subprocess_shell",
})
# os.* functions that run programs.
FORBIDDEN_OS = frozenset({
    "system", "popen", "fork", "forkpty", "posix_spawn", "posix_spawnp", "execv", "execve", "execl",
    "execle", "execlp", "execlpe", "execvp", "execvpe", "spawnl", "spawnle", "spawnlp", "spawnlpe",
    "spawnv", "spawnve", "spawnvp", "spawnvpe", "startfile",
})
DYNAMIC_IMPORT = frozenset({"__import__", "import_module"})


def _forbidden_module(name: str) -> bool:
    return any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN_MODULES)


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _module_name(path: Path, backend: Path) -> str:
    parts = list(path.relative_to(backend).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _module_file(name: str, backend: Path) -> Path | None:
    base = backend.joinpath(*name.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _resolve_relative(module: str, node: ast.ImportFrom, path: Path) -> str:
    package = module.split(".") if path.name == "__init__.py" else module.split(".")[:-1]
    if node.level > 1:
        package = package[: len(package) - (node.level - 1)]
    return ".".join([*package, node.module] if node.module else package)


def _scan_import_from(node: ast.ImportFrom, base: str, rel: str) -> list[str]:
    hits = []
    for alias in node.names:
        if base == "os" and alias.name in FORBIDDEN_OS:
            hits.append(f"{rel}:{node.lineno}: imports os.{alias.name}")
        if alias.name in FORBIDDEN_ATTRIBUTES:
            hits.append(f"{rel}:{node.lineno}: imports {base}.{alias.name}")
    return hits


def _scan_attribute(node: ast.Attribute, rel: str) -> list[str]:
    dotted = _dotted(node) or ""
    if node.attr in FORBIDDEN_ATTRIBUTES:
        return [f"{rel}:{node.lineno}: uses {dotted or node.attr}"]
    if dotted.startswith("os.") and node.attr in FORBIDDEN_OS:
        return [f"{rel}:{node.lineno}: uses {dotted}"]
    if "." in dotted and _forbidden_module(dotted.rsplit(".", 1)[0]):
        return [f"{rel}:{node.lineno}: uses {dotted}"]
    return []


def _scan(path: Path, module: str, rel: str) -> tuple[list[str], list[str]]:
    """Return (hits, first-party module names imported) for one file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    hits: list[str] = []
    imported: list[str] = []

    def note(line: int, name: str) -> None:
        if _forbidden_module(name):
            hits.append(f"{rel}:{line}: imports {name}")
        if name.split(".")[0] in FIRST_PARTY:
            imported.append(name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                note(node.lineno, alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = (node.module or "") if node.level == 0 else _resolve_relative(module, node, path)
            note(node.lineno, base)
            for alias in node.names:
                note(node.lineno, f"{base}.{alias.name}" if base else alias.name)
            hits.extend(_scan_import_from(node, base, rel))
        elif isinstance(node, ast.Attribute):
            hits.extend(_scan_attribute(node, rel))
        elif isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            if name in DYNAMIC_IMPORT:
                first = node.args[0] if node.args else None
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    note(node.lineno, first.value)
                if module != APP_MODULE:
                    hits.append(f"{rel}:{node.lineno}: dynamic import ({name}) outside {APP_MODULE}")
    return hits, imported


def reachable_modules(root: Path) -> list[tuple[str, Path]]:
    """Every first-party module reachable from backend/jhp/api/, in discovery order."""
    backend = Path(root) / BACKEND
    queue = [(_module_name(p, backend), p) for p in sorted((Path(root) / API_PACKAGE).rglob("*.py"))]
    seen: dict[str, Path] = {}
    while queue:
        module, path = queue.pop(0)
        if module in seen:
            continue
        seen[module] = path
        _, imported = _scan(path, module, path.as_posix())
        for name in imported:
            # `from jhp.x import y` names either a module (jhp/x/y.py) or an attribute of jhp.x.
            for candidate in (name, name.rsplit(".", 1)[0]):
                target = _module_file(candidate, backend)
                if target is not None and candidate not in seen:
                    queue.append((candidate, target))
    return list(seen.items())


def find_hits(root: Path) -> list[str]:
    root = Path(root)
    hits: list[str] = []
    for module, path in reachable_modules(root):
        found, _ = _scan(path, module, path.relative_to(root).as_posix())
        hits.extend(found)
    return sorted(set(hits))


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
