"""DocumentsRepo over `documents` (contracts.ports.DocumentsRepo) plus the reads behind the documents endpoints.

Path convention (see jhp.api.routers.documents): a path starting with `blobs/` is relative to
JHP_DATA_DIR, any other path is relative to JHP_WORKSPACE_DIR.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import Engine, insert, select

from contracts import tables
from contracts.api_models import DocumentCreate, DocumentInfo
from jhp.db._time import parse_ts, to_text, utc_now
from jhp.db.engine import read_connection, write_transaction
from jhp.db.errors import NotFoundError

D = tables.documents


BLOBS_PREFIX = "blobs/"
CV_KINDS = ("tailored_pdf", "tailored_tex")


def locate(config, path: str) -> tuple:
    """(sandbox root, relative path) of a stored document path.

    `blobs/...` resolves below JHP_DATA_DIR and keeps the `blobs` component in the relative path, so the sandbox walks
    it with O_NOFOLLOW like every other component (a worker-planted `blobs` symlink cannot redirect reads). Any other
    path is relative to JHP_WORKSPACE_DIR. The roots themselves are the container's mount points.
    """
    return (config.data_dir, path) if path.startswith(BLOBS_PREFIX) else (config.workspace_dir, path)


@dataclass(frozen=True)
class StoredDocument:
    id: int
    kind: str
    path: str
    mime: str | None


class SqlDocumentsRepo:
    def __init__(self, engine: Engine, now=utc_now) -> None:
        self._engine = engine
        self._now = now

    def add(self, doc: DocumentCreate) -> int:
        report = doc.guard_report.model_dump_json() if doc.guard_report else None
        if doc.job_id is not None:
            with read_connection(self._engine) as conn:
                if conn.execute(select(tables.jobs.c.job_id).where(tables.jobs.c.job_id == doc.job_id)).first() is None:
                    raise NotFoundError(doc.job_id)
        with write_transaction(self._engine) as conn:
            result = conn.execute(insert(D).values(
                job_id=doc.job_id, kind=doc.kind, path=doc.path, sha256=doc.sha256, size=doc.size, mime=doc.mime,
                guard_report=report, created_at=to_text(self._now())))
            return int(result.inserted_primary_key[0])

    def list_for_job(self, job_id: str) -> list[DocumentInfo]:
        with read_connection(self._engine) as conn:
            if conn.execute(select(tables.jobs.c.job_id).where(tables.jobs.c.job_id == job_id)).first() is None:
                raise NotFoundError(job_id)
            rows = conn.execute(select(D).where(D.c.job_id == job_id).order_by(D.c.id)).all()
        rows = _current_cv_first(rows)
        return [DocumentInfo(id=r.id, job_id=r.job_id, kind=r.kind, file_name=r.path.rsplit("/", 1)[-1][:200],
                             sha256=r.sha256, size=r.size or 0, mime=r.mime or "application/octet-stream",
                             created_at=parse_ts(r.created_at)) for r in rows]

    def get(self, document_id: int) -> StoredDocument | None:
        with read_connection(self._engine) as conn:
            row = conn.execute(select(D.c.id, D.c.kind, D.c.path, D.c.mime).where(D.c.id == document_id)).first()
        return StoredDocument(row.id, row.kind, row.path, row.mime) if row else None

    def all_for_export(self) -> list[StoredDocument]:
        with read_connection(self._engine) as conn:
            rows = conn.execute(select(D.c.id, D.c.kind, D.c.path, D.c.mime).order_by(D.c.id)).all()
        return [StoredDocument(r.id, r.kind, r.path, r.mime) for r in rows]


def _current_cv_first(rows) -> list:
    """The CV as PDF, then its LaTeX source, then everything else in order. A rebuilt CV replaces the older one."""
    newest = {r.kind: r for r in rows if r.kind in CV_KINDS}
    return [newest[k] for k in CV_KINDS if k in newest] + [r for r in rows if r.kind not in CV_KINDS]


def guard_report_json(text: str | None) -> dict | None:
    return json.loads(text) if text else None
