"""SQLAlchemy Core access to the tables WP8 touches: `profile` (owner) and INSERT-only `tasks`."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Engine, insert, select, update

from contracts import tables
from contracts.models import Profile, ProfileUpdate, TaskKind

PROFILE_ID = 1
_JSON_COLUMNS = (
    "target_titles", "include_keywords", "exclude_keywords", "role_families", "target_locations", "work_modes",
    "languages", "hard_filters", "excluded_companies", "salary_expectation", "rubric_weights",
)
_SCALAR_COLUMNS = (
    "template_id", "headline", "summary", "visa", "min_score", "max_prepare_per_run", "max_score_per_run",
    "max_cv_pages", "cover_letters_enabled",
)
_UPDATE_FIELDS = (*_SCALAR_COLUMNS, *_JSON_COLUMNS)


def _to_row(update_model: ProfileUpdate) -> dict[str, Any]:
    dumped = update_model.model_dump(mode="json")
    row: dict[str, Any] = {name: dumped[name] for name in _SCALAR_COLUMNS}
    row["cover_letters_enabled"] = int(bool(dumped["cover_letters_enabled"]))
    for name in _JSON_COLUMNS:
        row[name] = None if dumped[name] is None else json.dumps(dumped[name], sort_keys=True)
    return row


def _from_row(row: Any) -> Profile:
    data: dict[str, Any] = {"version": row["version"], "base_cv_document_id": row["base_cv_document_id"]}
    for name in _SCALAR_COLUMNS:
        data[name] = row[name]
    data["cover_letters_enabled"] = bool(row["cover_letters_enabled"])
    for name in _JSON_COLUMNS:
        raw = row[name]
        if raw is not None:
            data[name] = json.loads(raw)
    return Profile.model_validate({k: v for k, v in data.items() if v is not None or k in {"base_cv_document_id"}})


class SqlProfileRepo:
    """Implements contracts.ports.ProfileRepo (get, set_base_cv_document) plus the wizard's `update`."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self) -> Profile:
        with self._engine.connect() as conn:
            row = conn.execute(select(tables.profile).where(tables.profile.c.id == PROFILE_ID)).mappings().first()
        return Profile() if row is None else _from_row(row)

    def update(self, new: ProfileUpdate) -> Profile:
        """Replace every client-owned field; bump `version` only when the content actually changed."""
        values = _to_row(new)
        with self._engine.begin() as conn:
            row = conn.execute(select(tables.profile).where(tables.profile.c.id == PROFILE_ID)).mappings().first()
            if row is None:
                conn.execute(insert(tables.profile).values(id=PROFILE_ID, version=1, **values))
            else:
                changed = any(row[name] != values[name] for name in _UPDATE_FIELDS)
                if changed:
                    conn.execute(
                        update(tables.profile).where(tables.profile.c.id == PROFILE_ID)
                        .values(version=row["version"] + 1, **values)
                    )
        return self.get()

    def set_base_cv_document(self, document_id: int) -> None:
        with self._engine.begin() as conn:
            exists = conn.execute(select(tables.profile.c.id).where(tables.profile.c.id == PROFILE_ID)).first()
            if exists is None:
                conn.execute(insert(tables.profile).values(id=PROFILE_ID, version=1, base_cv_document_id=document_id))
            else:
                conn.execute(
                    update(tables.profile).where(tables.profile.c.id == PROFILE_ID)
                    .values(base_cv_document_id=document_id)
                )


class SqlTaskQueue:
    """Column-level INSERT into `tasks` (SHARED_WRITERS['tasks']['WP8']): kind, payload, created_at."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def enqueue(self, kind: TaskKind, payload: dict[str, Any]) -> int:
        created = datetime.now(timezone.utc).isoformat()
        with self._engine.begin() as conn:
            result = conn.execute(
                insert(tables.tasks).values(kind=kind.value, payload=json.dumps(payload, sort_keys=False), created_at=created)
            )
            return int(result.inserted_primary_key[0])

    def status(self, task_id: int) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(select(tables.tasks.c.status).where(tables.tasks.c.id == task_id)).scalar()
