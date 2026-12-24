"""Static serving of the built single-page app (frontend/dist) from the api container.

The api is the only HTTP server in the stack (the edge container relays raw TCP), so it also serves the UI. The
files are read-only, root-owned and live inside the image (`jhp/static`); nothing here reads user data or the
workspace. Rules, each pinned by backend/tests/api_core/test_spa.py:
  * GET only. The catch-all is registered after every router, so no API route or /healthz is shadowed, and a path
    under /api that matches no route answers a JSON 404, never the shell.
  * A path that names a file is served from the static root only (no `..`, no backslash, no NUL, no dotfiles,
    resolved path must stay inside the root); a missing file is a 404, never the shell.
  * A path without a file extension is a client-side route (/jobs/123): it gets index.html.
  * Hashed bundles under /assets/ are immutable for a year; everything else must be revalidated.
The strict CSP and the other security headers are added to every response by the guard middleware, not here.
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse, JSONResponse

log = logging.getLogger("jhp.api")

PACKAGED_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
INDEX = "index.html"
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
    ".ico": "image/x-icon", ".webp": "image/webp", ".woff2": "font/woff2", ".woff": "font/woff", ".txt": "text/plain; charset=utf-8",
    ".map": "application/json", ".webmanifest": "application/manifest+json",
}


def resolve_static_dir(candidate: Path | None = None) -> Path | None:
    """The directory to serve, or None when there is no built UI there (development, API-only tests)."""
    root = (candidate if candidate is not None else PACKAGED_STATIC_DIR).resolve()
    return root if (root / INDEX).is_file() else None


def _is_api(path: str) -> bool:
    """Same spelling rule as the access-token guard: case-insensitive, leading slashes ignored."""
    return ("/" + path.lstrip("/")).lower().startswith("/api")


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": "not found"}, status_code=404)


def _clean_segments(relative: str) -> bool:
    """No empty, dot, dotfile, backslash or NUL segment: nothing that could name a file outside the root."""
    return not any(part in ("", ".", "..") or part.startswith(".") or "\\" in part or "\x00" in part
                   for part in relative.split("/"))


MAX_PATH_CHARS = 512
MAX_SEGMENT_CHARS = 128


def _safe_file(root: Path, relative: str) -> Path | None:
    if not _clean_segments(relative) or len(relative) > MAX_PATH_CHARS or any(len(p) > MAX_SEGMENT_CHARS for p in relative.split("/")):
        return None  # no shipped file has such a name; also keeps the file system from raising on absurd names
    try:
        target = (root / relative).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            return None
    except (OSError, ValueError):
        return None
    return target


def _file_response(target: Path, relative: str) -> Response:
    content_type = CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
    cache = IMMUTABLE if relative.startswith("assets/") else REVALIDATE
    return FileResponse(target, media_type=content_type, headers={"cache-control": cache})


def mount_spa(app: FastAPI, static_dir: Path | None = None) -> bool:
    """Add the catch-all GET route. Call it after every router has been included. Returns whether a UI was found."""
    root = resolve_static_dir(static_dir)
    if root is None:
        log.info("no built UI found; serving the API only")
        return False

    def serve(full_path: str = "") -> Response:
        if _is_api(full_path):
            return _not_found()
        relative = full_path.strip("/") if full_path.endswith("/") else full_path
        if relative == "":
            return _file_response(root / INDEX, INDEX)
        if "." in relative.rsplit("/", 1)[-1]:
            target = _safe_file(root, relative)
            return _file_response(target, relative) if target is not None else _not_found()
        if not _clean_segments(relative) or relative == "assets" or relative.startswith("assets/"):
            return _not_found()
        return _file_response(root / INDEX, INDEX)

    app.add_api_route("/{full_path:path}", serve, methods=["GET"], include_in_schema=False)
    return True
