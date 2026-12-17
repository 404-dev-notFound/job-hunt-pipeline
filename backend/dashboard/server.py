"""Local dashboard server for the job tracker (http://127.0.0.1:8765).

Reads Job_Applications_Tracker.xlsx (the storage) and writes the user's edits back into it.
Binds to 127.0.0.1 only, checks the Host header (DNS-rebinding guard) and requires a custom header
plus a JSON body on writes, so other websites cannot change the tracker.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PIPELINE = Path(__file__).resolve().parent.parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from dashboard.sandbox import content_type_for, header_value, safe_join  # noqa: E402
from dashboard.workbook_api import EditError, WorkbookLocked, find_workbook, load_data, save_edit  # noqa: E402

DEFAULT_ROOT = PIPELINE.parent
DEFAULT_PORT = 8765
STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 10_000
JOB_PATH = re.compile(r"^/api/jobs/(JOB-\d{4,})$")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
INTERNAL_ERROR = b'{"error": "internal error"}'
log = logging.getLogger("dashboard")


class Handler(BaseHTTPRequestHandler):
    server_version = "JobDashboard/1.0"
    root: Path = DEFAULT_ROOT

    # ---------- helpers ----------
    def log_message(self, fmt: str, *args: Any) -> None:  # quiet console
        log.debug(fmt, *args)

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _send(self, status: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        headers = {"Content-Type": ctype, "Content-Length": str(len(body)),
                   "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", **(extra or {})}
        try:
            safe = [(header_value(key), header_value(value)) for key, value in headers.items()]
        except ValueError:
            # Never emit a header that could split the response; answer with fixed headers instead.
            log.error("refused to send a response header containing CR, LF or NUL")
            status, body = 500, INTERNAL_ERROR
            safe = [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body))),
                    ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                    ("Cache-Control", "no-store")]
        self.send_response(status)
        for key, value in safe:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"),
                   "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _file(self, path: Path | None, csp: bool) -> None:
        """Serve a file that safe_join (or a constant) produced; 404 when there is none or it cannot be read."""
        if path is None:
            self._not_found()
            return
        try:
            body = path.read_bytes()
        except OSError:
            self._not_found()
            return
        extra = {"Cache-Control": "no-cache"}
        if csp:
            extra["Content-Security-Policy"] = CSP
        self._send(200, body, content_type_for(path.name), extra)

    def _not_found(self) -> None:
        self._json(404, {"error": "not found"})

    # ---------- routes ----------
    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            self._json(403, {"error": "forbidden host"})
            return
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._file(STATIC / "index.html", csp=True)
        elif path.startswith("/static/"):
            self._file(safe_join(STATIC, path[len("/static/"):]), csp=True)
        elif path == "/api/data":
            self._json(200, load_data(self.root))
        elif path == "/api/meta":
            wb = find_workbook(self.root)
            self._json(200, {"workbook": str(wb) if wb else None, "modified": wb.stat().st_mtime if wb else None})
        elif path.startswith("/files/"):
            self._file(safe_join(self.root / "applications", path[len("/files/"):]), csp=False)
        else:
            self._not_found()

    def do_POST(self) -> None:  # noqa: N802
        match = JOB_PATH.match(urlparse(self.path).path)
        if not self._host_ok() or self.headers.get("X-Dashboard") != "1" or \
                not self.headers.get("Content-Type", "").startswith("application/json"):
            self._json(403, {"error": "forbidden"})
            return
        if not match:
            self._not_found()
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._json(400, {"error": "body missing or too large"})
            return
        try:
            fields = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(fields, dict):
                raise ValueError("expected a JSON object")
        except ValueError as exc:
            self._json(400, {"error": f"invalid JSON: {exc}"})
            return
        try:
            path = save_edit(self.root, match.group(1), fields)
        except WorkbookLocked:
            self._json(423, {"error": "The tracker is open in Excel. Close it and the change will be saved.",
                             "locked": True})
            return
        except EditError as exc:
            self._json(400, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 – report, never crash the server
            log.exception("save failed")
            self._json(500, {"error": f"save failed: {type(exc).__name__}"})
            return
        self._json(200, {"ok": True, "workbook": str(path)})


class _Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second server bind the same port silently; keep it off so a
    # second launch fails to bind and just opens the browser on the running one.
    allow_reuse_address = False
    daemon_threads = True


def create_server(root: Path, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"root": Path(root)})
    return _Server(("127.0.0.1", port), handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Job tracker dashboard")
    parser.add_argument("--root", default=str(DEFAULT_ROOT))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = create_server(Path(args.root), args.port)
    except OSError:
        # Already running (port in use): just open it.
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    if not args.no_browser:
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
