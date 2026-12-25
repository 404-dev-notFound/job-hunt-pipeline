"""Worker-side client for the scanner sidecar (contract A5). Implements `contracts.ports.ScannerClient`.

Only the worker imports this module (the api package has no outbound code). The token is read from
the single mounted file, sent as `X-Scanner-Token`, and never appears in an error message or log.
A malformed or oversize NDJSON line is skipped and counted, never fatal to the scan.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import httpx
from contracts.models import (
    MAX_NDJSON_LINE_BYTES,
    FetchPostingResponse,
    LivenessItem,
    LivenessQuery,
    LivenessRequest,
    LivenessResponse,
    NetHit,
    ScanRequest,
    parse_scanner_line,
)
from pydantic import ValidationError

TOKEN_PATTERN = re.compile(r"^[0-9a-f]{64}$")
DEFAULT_URL = "http://scanner:8080"
DEFAULT_TOKEN_FILE = "/run/jhp-secrets/scanner.token"
PAGE_REFUSALS = frozenset({400, 403, 422, 502})  # 401, 408, 5xx and 503 (busy) are about the sidecar
ERROR_CODE = re.compile(r"[a-z0-9_]{1,60}")
SCAN_READ_TIMEOUT_S = 3700.0  # the scan budget is at most 3600 s; lines keep arriving while it runs


class ScannerError(RuntimeError):
    """The scanner could not be reached or answered unusably. Never carries the token.

    `code` is the scanner's own error code for this request (`robots_disallowed`, `upstream_http_404`, ...); None when the
    sidecar itself is the problem (down, busy, wrong token)."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class HttpScannerClient:
    def __init__(self, base_url: str, token: str, *, transport: httpx.BaseTransport | None = None) -> None:
        if not TOKEN_PATTERN.fullmatch(token):
            raise ScannerError("scanner token is malformed")
        self.base_url = base_url.rstrip("/")
        self._headers = {"x-scanner-token": token}
        self._http = httpx.Client(
            base_url=self.base_url,
            transport=transport,
            timeout=httpx.Timeout(30.0, read=SCAN_READ_TIMEOUT_S),
            follow_redirects=False,
        )
        self.skipped_lines = 0
        self.last_liveness_hosts: list[NetHit] = []

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> HttpScannerClient:
        source = os.environ if env is None else env
        try:
            token = Path(source.get("JHP_SCANNER_TOKEN_FILE", DEFAULT_TOKEN_FILE)).read_text(encoding="ascii").strip()
        except OSError as err:
            raise ScannerError("scanner token file is unreadable") from err
        return cls(source.get("JHP_SCANNER_URL", DEFAULT_URL), token)

    def close(self) -> None:
        self._http.close()

    def _fail(self, what: str, response: httpx.Response | None = None) -> ScannerError:
        return ScannerError(f"scanner {what}" + (f" (HTTP {response.status_code})" if response is not None else ""))

    def scan(self, req: ScanRequest) -> Iterator[Any]:
        self.skipped_lines = 0
        try:
            with self._http.stream("POST", "/v1/scan", headers=self._headers, json=req.model_dump(mode="json")) as response:
                if response.status_code != 200:
                    raise self._fail("refused the scan", response)
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    if len(line.encode("utf-8")) > MAX_NDJSON_LINE_BYTES:
                        self.skipped_lines += 1
                        continue
                    try:
                        yield parse_scanner_line(line)
                    except (ValueError, ValidationError, RecursionError):  # RecursionError: thousands of nested brackets
                        self.skipped_lines += 1
        except httpx.HTTPError as err:
            raise ScannerError(f"scanner unreachable ({type(err).__name__})") from err

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        try:
            response = self._http.post(path, headers=self._headers, json=body)
        except httpx.HTTPError as err:
            raise ScannerError(f"scanner unreachable ({type(err).__name__})") from err
        if response.status_code != 200:
            raise ScannerError(str(self._fail(f"refused {path}", response)), self._refusal(response))
        try:
            return response.json()
        except (ValueError, RecursionError) as err:
            raise self._fail(f"answered {path} with invalid JSON") from err

    @staticmethod
    def _refusal(response: httpx.Response) -> str | None:
        """The error code in the body of a refusal that is about the requested page."""
        if response.status_code not in PAGE_REFUSALS:
            return None
        try:
            code = response.json().get("error")
        except (ValueError, RecursionError, AttributeError):
            return None
        return code if isinstance(code, str) and ERROR_CODE.fullmatch(code) else None

    def fetch_posting(self, url: str) -> FetchPostingResponse:
        try:
            return FetchPostingResponse.model_validate(self._post("/v1/fetch-posting", {"url": url}))
        except ValidationError as err:
            raise self._fail("answered fetch-posting off contract") from err

    def liveness(self, items: list[LivenessQuery]) -> list[LivenessItem]:
        try:
            result = LivenessResponse.model_validate(self._post("/v1/liveness", LivenessRequest(items=items).model_dump(mode="json")))
        except ValidationError as err:
            raise self._fail("answered liveness off contract") from err
        self.last_liveness_hosts = result.hosts
        return result.items
