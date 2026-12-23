"""Queue a `parse_cv` task (INSERT-only into `tasks`, allowed by contracts.tables.SHARED_WRITERS for WP5)."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime

from contracts import tables
from contracts.models import TaskKind
from sqlalchemy import Engine


class TaskQueue:
    def __init__(self, engine: Engine, now: Callable[[], datetime]) -> None:
        self._engine, self._now = engine, now

    def enqueue_parse_cv(self, document_id: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(tables.tasks.insert().values(
                kind=TaskKind.PARSE_CV.value, payload=json.dumps({"document_id": document_id}), created_at=self._now().isoformat()))
            return int(result.inserted_primary_key[0])
