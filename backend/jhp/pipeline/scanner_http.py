"""HTTP ScannerClient for the scanner sidecar (contract A5). Egress code: lives in the worker, never in the api.

The token is read from JHP_SCANNER_TOKEN_FILE on every request and sent only as X-Scanner-Token; it is never
logged. Responses are streamed: an NDJSON line is cut at MAX_NDJSON_LINE_BYTES, a malformed or oversized line is
skipped and counted (never fails the scan), and redirects are not followed.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from contracts.models import (
    MAX_NDJSON_LINE_BYTES,
    FetchPostingResponse,
    LivenessItem,
    LivenessQuery,
    LivenessRequest,
    LivenessResponse,
    ScanRequest,
    parse_scanner_line,
)
from contracts.ports import ScannerLine

log = logging.getLogger("jhp.scanner")
TOKEN_HEADER = "X-Scanner-Token"
DEFAULT_URL = "http://scanner:8080"
DEFAULT_TOKEN_FILE = "/run/jhp-secrets/scanner.token"
MAX_JSON_BYTES = 8 * 1024 * 1024


class ScannerError(Exception):
    """The scanner could not be reached or answered with an error status (no response body is included)."""


def validate_base_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("scanner URL must be http(s)://host[:port] without credentials")
    return f"{parsed.scheme}://{parsed.netloc}"


def split_lines(chunks: Iterator[bytes], limit: int = MAX_NDJSON_LINE_BYTES) -> Iterator[tuple[bytes | None, bool]]:
    """Yield (line, ok). An over-long line yields (None, False) once and is discarded up to its newline."""
    buffer, discarding = bytearray(), False
    for chunk in chunks:
        start = 0
        while start < len(chunk):
            newline = chunk.find(b"\n", start)
            end = len(chunk) if newline < 0 else newline
            if not discarding:
                buffer.extend(chunk[start:end])
                if len(buffer) > limit:
                    buffer.clear()
                    discarding = True
                    yield None, False
            if newline < 0:
                break
            if not discarding and buffer.strip():
                yield bytes(buffer), True
            buffer.clear()
            discarding = False
            start = newline + 1
    if not discarding and buffer.strip():
        yield bytes(buffer), True


class HttpScannerClient:
    def __init__(self, base_url: str | None = None, token_file: str | os.PathLike[str] | None = None,
                 timeout_s: float = 700.0, transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = validate_base_url(base_url or os.environ.get("JHP_SCANNER_URL", DEFAULT_URL))
        self.token_file = Path(token_file or os.environ.get("JHP_SCANNER_TOKEN_FILE", DEFAULT_TOKEN_FILE))
        self._client = httpx.Client(timeout=timeout_s, follow_redirects=False, trust_env=False, transport=transport)
        self.skipped_lines = 0

    def close(self) -> None:
        self._client.close()

    def _headers(self) -> dict[str, str]:
        try:
            token = self.token_file.read_text(encoding="ascii").strip()
        except OSError as exc:
            raise ScannerError("scanner token file unreadable") from exc
        if not token:
            raise ScannerError("scanner token file is empty")
        return {TOKEN_HEADER: token, "Accept": "application/x-ndjson"}

    def scan(self, req: ScanRequest) -> Iterator[ScannerLine]:
        self.skipped_lines = 0
        try:
            with self._client.stream("POST", f"{self.base_url}/v1/scan", json=req.model_dump(mode="json"),
                                     headers=self._headers()) as response:
                if response.status_code != 200:
                    raise ScannerError(f"scanner answered HTTP {response.status_code}")
                for raw, ok in split_lines(response.iter_bytes()):
                    parsed = self._parse(raw) if ok and raw is not None else None
                    if parsed is None:
                        self.skipped_lines += 1
                        continue
                    yield parsed
        except httpx.HTTPError as exc:
            raise ScannerError(f"scanner request failed: {type(exc).__name__}") from exc

    @staticmethod
    def _parse(raw: bytes) -> ScannerLine | None:
        try:
            return parse_scanner_line(raw)
        except (ValueError, ValidationError, RecursionError):
            return None

    def _post_json(self, path: str, body: dict) -> bytes:
        try:
            response = self._client.post(f"{self.base_url}{path}", json=body, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ScannerError(f"scanner request failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise ScannerError(f"scanner answered HTTP {response.status_code}")
        if len(response.content) > MAX_JSON_BYTES:
            raise ScannerError("scanner response too large")
        return response.content

    def fetch_posting(self, url: str) -> FetchPostingResponse:
        content = self._post_json("/v1/fetch-posting", {"url": url})
        return FetchPostingResponse.model_validate_json(content)

    def liveness(self, items: list[LivenessQuery]) -> list[LivenessItem]:
        request = LivenessRequest(items=items)
        content = self._post_json("/v1/liveness", request.model_dump(mode="json", exclude_none=True))
        return LivenessResponse.model_validate_json(content).items
