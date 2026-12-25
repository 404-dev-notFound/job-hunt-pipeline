"""Jobs prepared under earlier rules whose new score says Skip.

They leave "Ready to review" for "Below threshold" with the reason in the job's history; documents, folder and score rows
stay. Only when the user has not touched the job: any sign of their work (a review, a note, a date, a contact, a decision
on a CV change, a status they set) leaves it where it is, with the new score and reason shown on its page. Statuses that
belong to the user (Applied, Skipped, ...) are never read as prepared, and the repository refuses to change them.
"""
from __future__ import annotations

from contracts import tables
from sqlalchemy import Engine, exists, or_, select

from jhp.scoring.evaluate import EvaluationResult, sanitize_model_text

PREPARED = "Ready to review"
DEMOTED_NOTE = "Re-scored under the new rules: "
NOTE_MAX = 500  # contracts.api_models.StatusEvent.note


def prepared_and_untouched(engine: Engine, job_id: str) -> bool:
    j, e, c, d = tables.jobs, tables.status_events, tables.contacts, tables.cv_decisions
    touched = or_(
        *(column.is_not(None) for column in (j.c.applied_at, j.c.emailed_at, j.c.linkedin_at, j.c.reviewed_at, j.c.follow_up_due)),
        j.c.notes.is_not(None) & (j.c.notes != ""), j.c.updated_by.is_not_distinct_from("user"),
        exists().where(e.c.job_id == job_id, e.c.source == "user"), exists().where(c.c.job_id == job_id), exists().where(d.c.job_id == job_id))
    with engine.connect() as conn:
        return conn.execute(select(j.c.job_id).where(j.c.job_id == job_id, j.c.status == PREPARED, ~touched)).first() is not None


def skip_reason(outcome: EvaluationResult) -> str:
    failed = [outcome.gates.gates[name].note for name in outcome.gates.failed]
    if failed:
        return "; ".join(failed)
    unmet = [r.requirement for r in outcome.requirements if r.importance == "critical" and r.match == "no"]
    if unmet:
        return "a critical requirement is not met: " + "; ".join(unmet)
    return f"the score is now {outcome.record.score_5}"


def demotion_note(outcome: EvaluationResult) -> str:
    return DEMOTED_NOTE + sanitize_model_text(skip_reason(outcome), NOTE_MAX - len(DEMOTED_NOTE))
