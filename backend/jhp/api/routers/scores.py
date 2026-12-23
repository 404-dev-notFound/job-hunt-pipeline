"""GET /api/jobs/{id}/scores: the score history of one job (owner WP3).

The router is built by build_router(get_engine) instead of being exposed as a module-level `router`, because the
database dependency belongs to WP1 (jhp.api.deps) and does not exist yet: WP11's wiring calls
`app.include_router(build_router(get_engine))`. Read-only; nothing here writes.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from contracts import tables
from fastapi import APIRouter, HTTPException, Path
from sqlalchemy import Engine, select

from jhp.scoring.schema import JobScoreOut

JOB_ID_PATTERN = r"^J-\d{4,}$"
MAX_ROWS = 200


def _loads(value: str | None) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return None


def row_to_score(row: dict[str, Any]) -> JobScoreOut:
    return JobScoreOut(
        id=row["id"], job_id=row["job_id"], scorer=row["scorer"], fit_100=row["fit_100"], score_5=row["score_5"],
        band=row["band"], verdict=row["verdict"], confidence=row["confidence"], gates=_loads(row["gates"]),
        risk_flags=_loads(row["risk_flags"]), legitimacy_tier=row["legitimacy_tier"], triage_5=row["triage_5"],
        weights=_loads(row["weights"]), penalties=row["penalties"], rubric_version=row["rubric_version"],
        prompt_version=row["prompt_version"], profile_version=row["profile_version"], model=row["model"],
        tokens_in=row["tokens_in"], tokens_out=row["tokens_out"], filter_fail=_loads(row["filter_fail"]),
        created_at=row["created_at"],
    )


def list_scores(engine: Engine, job_id: str) -> list[JobScoreOut] | None:
    """Newest first; None when the job does not exist."""
    with engine.connect() as conn:
        if conn.execute(select(tables.jobs.c.job_id).where(tables.jobs.c.job_id == job_id)).first() is None:
            return None
        rows = conn.execute(select(tables.job_scores).where(tables.job_scores.c.job_id == job_id)
                            .order_by(tables.job_scores.c.id.desc()).limit(MAX_ROWS)).mappings().all()
    return [row_to_score(dict(r)) for r in rows]


def build_router(get_engine: Callable[[], Engine]) -> APIRouter:
    api = APIRouter()

    @api.get("/api/jobs/{job_id}/scores", response_model=list[JobScoreOut])
    def job_scores(job_id: str = Path(pattern=JOB_ID_PATTERN)) -> list[JobScoreOut]:
        scores = list_scores(get_engine(), job_id)
        if scores is None:
            raise HTTPException(status_code=404, detail="job not found")
        return scores

    return api
