"""run_now and dry_run tasks: queue a pipeline run (the worker loop executes queued runs)."""
from __future__ import annotations

from typing import Any

from contracts.models import TaskKind
from jhp.pipeline.store import RunActive, RunStore
from jhp.worker.registry import TaskContext, TaskFailed

TRIGGERS = ("manual", "onboarding")


def _queue(ctx: TaskContext, payload: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    trigger = payload.get("trigger", "manual")
    if trigger not in TRIGGERS:
        raise TaskFailed("bad_trigger")
    try:
        run_id = RunStore(ctx.engine).create_run(trigger, dry_run, ctx.clock())
    except RunActive as exc:
        raise TaskFailed("run_active") from exc
    return {"run_id": run_id}


def run_now(ctx: TaskContext, payload: dict[str, Any]) -> dict[str, Any]:
    return _queue(ctx, payload, dry_run=False)


def dry_run(ctx: TaskContext, payload: dict[str, Any]) -> dict[str, Any]:
    return _queue(ctx, payload, dry_run=True)


HANDLERS = {TaskKind.RUN_NOW: run_now, TaskKind.DRY_RUN: dry_run}
