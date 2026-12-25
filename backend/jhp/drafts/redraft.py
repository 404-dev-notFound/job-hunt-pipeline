"""Write the drafts of existing jobs again, without scoring them again or touching the CV or the job's status.

    docker compose exec worker python -m jhp.drafts.redraft J-0001 J-0008

Answers (and the cover letter, when the profile asks for one) are drafted from the facts confirmed now, through the same router,
caps and usage ledger as a pipeline run, and the launch page of a prepared job is refreshed. Prints codes, never draft text.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence

from contracts.ports import LLMError

from jhp.db.engine import create_db_engine, database_path
from jhp.drafts.service import DraftError
from jhp.pipeline.prepare_stage import write_launch_page
from jhp.pipeline.services import Services


async def _outcome(write: Callable[[str], Awaitable[object]], job_id: str) -> tuple[bool, str]:
    try:
        await write(job_id)
    except (DraftError, LLMError) as err:
        return False, f"not written ({err.code})"
    return True, "written"


async def redraft(svc: Services, job_id: str) -> tuple[bool, str]:
    """(all drafts written, one line for the user)."""
    view = svc.reads.job_view(job_id)
    if view is None:
        return False, f"{job_id}: unknown job"
    ok, text = await _outcome(svc.drafts.answers, job_id)
    parts = [f"answers {text}"]
    if svc.profile.get().cover_letters_enabled:
        cover_ok, text = await _outcome(svc.drafts.cover, job_id)
        ok, parts = ok and cover_ok, [*parts, f"cover letter {text}"]
    if view.prepared_at is not None and view.folder:
        write_launch_page(svc, view, view.folder)
        parts.append("launch page refreshed")
    return ok, f"{job_id}: {', '.join(parts)}"


async def _all(svc: Services, job_ids: Sequence[str]) -> bool:
    results = []
    for job_id in job_ids:
        ok, line = await redraft(svc, job_id)
        print(line)
        results.append(ok)
    return all(results)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jhp.drafts.redraft", description="Draft answers and cover letter again.")
    parser.add_argument("job_ids", nargs="+", metavar="JOB_ID")
    args = parser.parse_args(argv)
    from jhp.wiring import build_services  # the composition root imports this package

    svc = build_services(create_db_engine(database_path()))
    if svc is None:
        print("the app is not set up yet")
        return 1
    return 0 if asyncio.run(_all(svc, args.job_ids)) else 1


if __name__ == "__main__":
    sys.exit(main())
