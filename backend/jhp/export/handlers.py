"""Worker task handlers for the privacy tasks (export, delete_everything).

WP6's registry loads `HANDLERS` from modules in jhp/worker/handlers/ and calls `handler(ctx, payload)`. WP1 owns no file
there, so the wiring owner adds one line, `from jhp.export.handlers import HANDLERS `, in a module
such as jhp/worker/handlers/privacy.py (see the WP1 report). The handlers open their own services from the
environment (same config as the api), so they need nothing from `ctx` but the task id. Results go to tasks.result:
counts and notes only, never secrets or user text.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from contracts.models import TaskKind
from jhp.core.config import load_config
from jhp.db.bootstrap import open_services
from jhp.export.service import delete_everything, run_export


def handle_export(ctx: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    services = open_services(load_config(), migrate=False)
    try:
        return run_export(services).as_task_result()
    finally:
        services.close()


def handle_delete_everything(ctx: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    services = open_services(load_config(), migrate=False)
    try:
        return dict(delete_everything(services, ctx.task_id))
    finally:
        services.close()


HANDLERS: dict[TaskKind, Callable[..., dict[str, Any]]] = {
    TaskKind.EXPORT: handle_export,
    TaskKind.DELETE_EVERYTHING: handle_delete_everything,
}
