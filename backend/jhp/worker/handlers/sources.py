"""Task handler for `detect_source` (POST /api/sources/add-url), owned by WP2.

Registered the way jhp.worker.registry expects: `HANDLERS[kind](ctx, payload)`. The scanner client comes from
the wired services (`ctx.services.scanner`, or the scan stage's client) and falls back to the environment
(JHP_SCANNER_URL, JHP_SCANNER_TOKEN_FILE), so the handler works before and after Wave 2 wiring. It returns
the task result; saving the source is the user's confirmation step in the UI (POST /api/sources/custom),
never an automatic write.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from contracts.models import TaskKind
from jhp.sources.detect import run_detect_source
from jhp.sources.scanner_client import HttpScannerClient


def _wired_scanner(ctx: Any) -> Any:
    services = getattr(ctx, "services", None)
    if isinstance(services, Mapping):
        return services.get("scanner")
    return getattr(services, "scanner", None) or getattr(getattr(services, "scan", None), "scanner", None)


def handle_detect_source(ctx: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    wired = _wired_scanner(ctx)
    if wired is not None:
        return run_detect_source(dict(payload), wired)
    # Nothing wired (before Wave 2): build a client from the environment and always close it.
    client = HttpScannerClient.from_env()
    try:
        return run_detect_source(dict(payload), client)
    finally:
        client.close()


HANDLERS: dict[TaskKind, Callable[..., dict[str, Any]]] = {TaskKind.DETECT_SOURCE: handle_detect_source}
