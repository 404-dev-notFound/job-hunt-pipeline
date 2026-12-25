"""Make the CV files of already prepared jobs again, for example after an update that fixes the CV itself.

    docker compose exec worker python -m jhp.cv.regenerate              # every prepared job, base CV, no AI call
    docker compose exec worker python -m jhp.cv.regenerate --tailor     # tailor again: one AI call per job, within the budget
    docker compose exec worker python -m jhp.cv.regenerate --job J-0001 --tailor

Only jobs the user has not acted on yet: an application that was sent keeps the CV it was sent with. Answers, drafts,
scores and statuses are not touched; the launch page is written again so that it links the new PDF. Prints job ids and results, never CV text.
"""
from __future__ import annotations

import argparse
import asyncio
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from contracts import tables
from contracts.models import USER_OWNED
from contracts.ports import LLMError
from sqlalchemy import Engine, select

from jhp.cv.builder import FATAL_LLM, CvPipeline
from jhp.llm.errors import stored_code


@dataclass(frozen=True)
class Rebuilt:
    job_id: str
    flag: str
    pdf: bool
    pages: int | None = None


def prepared_jobs(engine: Engine) -> list[str]:
    j = tables.jobs
    with engine.connect() as conn:
        rows = conn.execute(select(j.c.job_id, j.c.status).where(j.c.prepared_at.is_not(None)).order_by(j.c.job_id)).all()
    return [r.job_id for r in rows if r.status not in USER_OWNED]


async def regenerate(cv: CvPipeline, job_ids: Iterable[str], *, tailor: bool, refresh: Callable[[str], None] = lambda _job_id: None) -> list[Rebuilt]:
    """One job after the other. A failing job is reported and skipped; a stopped budget or a refused key ends the batch."""
    done: list[Rebuilt] = []
    for job_id in job_ids:
        try:
            result = await cv.build(job_id, tailor=tailor)
            refresh(job_id)
        except LLMError as exc:
            done.append(Rebuilt(job_id, f"failed: {stored_code(exc)}", False))
            if exc.code in FATAL_LLM:
                break
        except Exception as exc:
            done.append(Rebuilt(job_id, f"failed: {type(exc).__name__}", False))
        else:
            done.append(Rebuilt(job_id, "base_used" if result.base_used else "tailored", result.pdf_document_id is not None, result.guard_report.pages))
    return done


Wired = tuple[Engine, CvPipeline, Callable[[str], None]]


def _wire() -> Wired:
    from jhp.db.engine import create_db_engine, database_path
    from jhp.pipeline.prepare_stage import write_launch_page
    from jhp.wiring import build_services  # the composition root imports this package

    engine = create_db_engine(database_path())
    svc = build_services(engine)
    if svc is None:
        raise SystemExit("the app is not set up yet")

    def refresh(job_id: str) -> None:
        view = svc.reads.job_view(job_id)
        if view is not None and view.folder:
            write_launch_page(svc, view, view.folder)

    return engine, svc.cv, refresh


def _pdf_note(row: Rebuilt) -> str:
    if not row.pdf:
        return "no PDF"
    return f"PDF ready ({row.pages} page{'' if row.pages == 1 else 's'})"


def _job_id(text: str) -> str:
    if not re.fullmatch(r"J-\d{4,}", text):
        raise argparse.ArgumentTypeError("a job id looks like J-0001")
    return text


def main(argv: Sequence[str] | None = None, wire: Callable[[], Wired] = _wire) -> int:
    parser = argparse.ArgumentParser(prog="python -m jhp.cv.regenerate", description="Make the CV files of prepared jobs again.")
    parser.add_argument("--job", type=_job_id, action="append", help="only this job (repeatable)")
    parser.add_argument("--tailor", action="store_true", help="tailor again with the AI (costs one call per job)")
    args = parser.parse_args(argv)
    engine, cv, refresh = wire()
    allowed = prepared_jobs(engine)
    wanted = args.job or allowed
    refused = [j for j in wanted if j not in allowed]
    for job_id in refused:
        print(f"{job_id}: skipped (not prepared, or you already acted on it)")
    rows = asyncio.run(regenerate(cv, [j for j in wanted if j in allowed], tailor=args.tailor, refresh=refresh))
    for row in rows:
        print(f"{row.job_id}: {row.flag}, {_pdf_note(row)}")
    return 1 if refused or any(not row.pdf for row in rows) else 0


if __name__ == "__main__":
    raise SystemExit(main())
