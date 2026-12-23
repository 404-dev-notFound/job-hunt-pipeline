"""Service wiring for the WP5 routes. WP11 calls `configure(...)` from jhp.wiring; tests override `get_services`."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from contracts.ports import JobsRepo, ProfileRepo
from fastapi import HTTPException

from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore
from jhp.cv.ports import JobReader
from jhp.cv.tasks import TaskQueue


@dataclass(frozen=True)
class CvApiServices:
    facts: FactStore
    docs: DocumentStore
    blobs: BlobStore
    profile: ProfileRepo
    jobs: JobsRepo
    job_reader: JobReader
    tasks: TaskQueue
    now: Callable[[], datetime]


_services: CvApiServices | None = None


def configure(services: CvApiServices | None) -> None:
    global _services
    _services = services


def get_services() -> CvApiServices:
    if _services is None:
        raise HTTPException(status_code=503, detail="the CV service is not configured")
    return _services
