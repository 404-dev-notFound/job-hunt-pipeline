"""Worker task handlers for the privacy tasks.

WP6's registry loads `HANDLERS` from handler modules; this one lives under jhp/export because WP1 owns
no jhp/worker/handlers file (see the WP1 report). Signature: handler(payload, services, task_id) -> result
dict (stored in tasks.result: no secrets, no user text).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from contracts.models import TaskKind
from jhp.db.bootstrap import Services
from jhp.export.service import delete_everything, run_export


def handle_export(payload: dict[str, Any], services: Services, task_id: int) -> dict[str, Any]:
    return run_export(services).as_task_result()


def handle_delete_everything(payload: dict[str, Any], services: Services, task_id: int) -> dict[str, Any]:
    return dict(delete_everything(services, task_id))


HANDLERS: dict[TaskKind, Callable[[dict[str, Any], Services, int], dict[str, Any]]] = {
    TaskKind.EXPORT: handle_export,
    TaskKind.DELETE_EVERYTHING: handle_delete_everything,
}
