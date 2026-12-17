"""Task handler for `detect_source` (POST /api/sources/add-url), owned by WP2.

The handler is a plain function of (payload, services): `services` is whatever the worker passes
(an object with a `scanner` attribute or a mapping with a "scanner" key), so the scanner client can
be injected and faked. It returns the task result; persisting the source is the user's confirmation
step in the UI (POST /api/sources/custom), never an automatic write.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from contracts.models import TaskKind
from jhp.sources.detect import run_detect_source


def _scanner(services: Any) -> Any:
    if isinstance(services, Mapping):
        return services["scanner"]
    return services.scanner


def handle_detect_source(payload: Mapping[str, Any], services: Any) -> dict[str, Any]:
    return run_detect_source(dict(payload), _scanner(services))


HANDLERS: dict[TaskKind, Callable[..., dict[str, Any]]] = {TaskKind.DETECT_SOURCE: handle_detect_source}
