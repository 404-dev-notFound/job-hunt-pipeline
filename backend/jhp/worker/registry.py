"""Task handler registry: every module in jhp/worker/handlers/ that exposes HANDLERS is loaded automatically.

    HANDLERS: dict[TaskKind, Callable]

A handler is sync or async and takes `(ctx, payload)` or just `(payload)`; `ctx` is a TaskContext (task id, kind,
engine, clock and the wired Services). It returns a small JSON-able dict (stored in tasks.result) or None, and
raises to fail the task: an LLMError keeps its machine code, any other exception becomes its class name.
Packages add handlers by dropping a module here; nobody edits this file. A module that fails to import, exposes
a malformed HANDLERS, or claims a kind another module already registered is skipped and listed in `errors`.
"""
from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any

from sqlalchemy import Engine

from contracts.models import TaskKind
from jhp.pipeline.services import acall
from jhp.worker import handlers as handlers_package

log = logging.getLogger("jhp.worker")


class TaskFailed(Exception):
    """Raise from a handler to fail the task with a machine-readable code (stored in tasks.error_code)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TaskContext:
    task_id: int
    kind: str
    engine: Engine
    clock: Any
    services: Any = None


@dataclass
class HandlerRegistry:
    handlers: dict[TaskKind, Callable[..., Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    owners: dict[TaskKind, str] = field(default_factory=dict)

    def get(self, kind: str) -> Callable[..., Any] | None:
        try:
            return self.handlers.get(TaskKind(kind))
        except ValueError:
            return None

    def _register(self, module_name: str, table: Any) -> None:
        if not isinstance(table, dict):
            self.errors.append(f"{module_name}: HANDLERS must be a dict")
            return
        for raw_kind, handler in table.items():
            try:
                kind = TaskKind(raw_kind)
            except ValueError:
                self.errors.append(f"{module_name}: unknown task kind {raw_kind!r}")
                continue
            if not callable(handler):
                self.errors.append(f"{module_name}: handler for {kind.value} is not callable")
            elif kind in self.handlers:
                self.errors.append(f"{module_name}: {kind.value} already handled by {self.owners[kind]}")
            else:
                self.handlers[kind] = handler
                self.owners[kind] = module_name


def load_handlers(package: ModuleType = handlers_package) -> HandlerRegistry:
    registry = HandlerRegistry()
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        name = f"{package.__name__}.{info.name}"
        try:
            module = importlib.import_module(name)
        except Exception as exc:
            registry.errors.append(f"{name}: import failed ({type(exc).__name__})")
            log.error("handler module failed to import", extra={"handler_module": name, "error": type(exc).__name__})
            continue
        table = getattr(module, "HANDLERS", None)
        if table is not None:
            registry._register(name, table)
    for message in registry.errors:
        log.error("handler registry: %s", message)
    return registry


async def invoke(handler: Callable[..., Any], ctx: TaskContext, payload: dict[str, Any]) -> Any:
    """Call `handler` with (ctx, payload), (payload) or () depending on its signature."""
    params = [p for p in inspect.signature(handler).parameters.values()
              if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    args: tuple[Any, ...] = (ctx, payload) if len(params) >= 2 else (payload,) if len(params) == 1 else ()
    return await acall(handler, *args)
