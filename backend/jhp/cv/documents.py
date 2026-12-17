"""Documents: the `documents` table (DocumentsRepo, WP5 owns it) and a path-safe blob store.

Relative paths follow one rule: `blobs/...` lives under JHP_DATA_DIR (api and worker both write there: uploads),
everything else (`applications/...`) under JHP_WORKSPACE_DIR (worker writes, api reads). Paths are validated by
the contract's RelativePath and re-checked here against the resolved root; symlinks are never followed.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from contracts import tables
from contracts.api_models import DocumentCreate
from contracts.models import GuardReport
from sqlalchemy import Engine, select

BLOB_PREFIX = "blobs/"
MAX_BLOB_BYTES = 25 * 1024 * 1024


class StorageError(OSError):
    """A path escapes its root, hits a symlink, or the file is missing."""


class BlobStore:
    def __init__(self, data_dir: str | os.PathLike[str], workspace_dir: str | os.PathLike[str]) -> None:
        self._data, self._workspace = Path(data_dir), Path(workspace_dir)

    def _resolve(self, rel: str) -> Path:
        root = (self._data if rel.startswith(BLOB_PREFIX) else self._workspace).resolve()
        target = (root / rel).resolve()
        if root not in target.parents:
            raise StorageError("path escapes its storage root")
        probe = root
        for part in Path(rel).parts:
            probe = probe / part
            if probe.is_symlink():
                raise StorageError("symlinks are not followed")
        return target

    def write(self, rel: str, data: bytes) -> tuple[str, int]:
        if len(data) > MAX_BLOB_BYTES:
            raise StorageError("file is too large")
        target = self._resolve(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return hashlib.sha256(data).hexdigest(), len(data)

    def path_of(self, rel: str) -> Path:
        return self._resolve(rel)

    def read(self, rel: str) -> bytes:
        target = self._resolve(rel)
        if not target.is_file():
            raise StorageError("file not found")
        return target.read_bytes()


@dataclass(frozen=True)
class DocumentRow:
    id: int
    job_id: str | None
    kind: str
    path: str
    sha256: str | None
    size: int | None
    mime: str | None
    guard_report: GuardReport | None
    created_at: datetime

    @property
    def file_name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


class DocumentStore:
    """Implements ports.DocumentsRepo (add) plus the reads WP5's own code needs."""

    def __init__(self, engine: Engine, now: Any) -> None:
        self._engine, self._now = engine, now

    def add(self, doc: DocumentCreate) -> int:
        report = doc.guard_report.model_dump_json() if doc.guard_report else None
        with self._engine.begin() as conn:
            result = conn.execute(tables.documents.insert().values(
                job_id=doc.job_id, kind=doc.kind, path=doc.path, sha256=doc.sha256, size=doc.size, mime=doc.mime,
                guard_report=report, created_at=self._now().isoformat()))
            return int(result.inserted_primary_key[0])

    @staticmethod
    def _row(row: Any) -> DocumentRow:
        return DocumentRow(row.id, row.job_id, row.kind, row.path, row.sha256, row.size, row.mime,
                           GuardReport.model_validate(json.loads(row.guard_report)) if row.guard_report else None,
                           datetime.fromisoformat(row.created_at))

    def get(self, doc_id: int) -> DocumentRow | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(tables.documents).where(tables.documents.c.id == doc_id)).first()
        return self._row(row) if row else None

    def latest(self, kind: str, job_id: str | None = None) -> DocumentRow | None:
        query = select(tables.documents).where(tables.documents.c.kind == kind).order_by(tables.documents.c.id.desc()).limit(1)
        query = query.where(tables.documents.c.job_id == job_id) if job_id else query.where(tables.documents.c.job_id.is_(None))
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
        return self._row(row) if row else None
