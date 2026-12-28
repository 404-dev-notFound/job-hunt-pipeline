"""Application follow-ups. State changes and their timeline entries commit together."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta, timezone

from sqlalchemy import Engine, insert, literal_column, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from contracts import tables
from contracts.api_models import FollowUp, FollowUpSchedule, FollowUpState, JobActivity
from jhp.db._time import parse_ts, to_text, utc_now
from jhp.db.engine import read_connection, write_transaction
from jhp.db.errors import ConflictError, NotFoundError

F = tables.job_followups
J = tables.jobs
C = tables.contacts
E = tables.event_log
OPEN = ("scheduled", "drafting", "draft_ready")
IN_PROGRESS = ("drafting", "sending")
TRANSITION_TIMEOUT = timedelta(minutes=10)


@dataclass(frozen=True)
class Work:
    followup: FollowUp
    revision: int
    gmail_message_id: str | None


def _view(row) -> FollowUp:
    return FollowUp(job_id=row.job_id, contact_id=row.contact_id, channel=row.channel, status=row.status,
                    due_at=parse_ts(row.due_at), updated_at=parse_ts(row.updated_at), draft_body=row.draft_body,
                    error_code=row.error_code)


class FollowUps:
    def __init__(self, engine: Engine, now=utc_now) -> None:
        self.engine, self.now = engine, now

    def get(self, job_id: str) -> FollowUp | None:
        with read_connection(self.engine) as conn:
            row = conn.execute(select(F).where(F.c.job_id == job_id)).first()
        return _view(row) if row else None

    def activities(self, job_id: str) -> list[JobActivity]:
        with read_connection(self.engine) as conn:
            rowid = literal_column("rowid")
            rows = conn.execute(select(rowid.label("id"), E.c.ts, E.c.action).where(
                E.c.object_type == "job", E.c.object_id == job_id).order_by(rowid.desc()).limit(200)).all()
        return [JobActivity(id=row.id, at=parse_ts(row.ts), action=row.action) for row in rows]

    def schedule(self, job_id: str, body: FollowUpSchedule) -> FollowUp:
        if body.due_at.utcoffset() is None:
            raise ConflictError("Include a time zone for the follow-up.")
        due = body.due_at.astimezone(timezone.utc)
        if due <= self.now():
            raise ConflictError("Choose a future time for the follow-up.")
        with write_transaction(self.engine) as conn:
            job = conn.execute(select(J.c.status).where(J.c.job_id == job_id)).first()
            if job is None:
                raise NotFoundError(job_id)
            if job.status != "Applied":
                raise ConflictError("Record the application before scheduling a follow-up.")
            contact = conn.execute(select(C).where(C.c.id == body.contact_id, C.c.job_id == job_id)).first()
            if contact is None:
                raise NotFoundError(str(body.contact_id))
            if body.channel == "gmail" and (not contact.email or not body.gmail_message_id):
                raise ConflictError("Gmail needs a contact email and the original sent message's Message-ID.")
            prior = conn.execute(select(F).where(F.c.job_id == job_id)).first()
            if prior and prior.status in (*OPEN, "sending", "delivery_unknown"):
                raise ConflictError("Resolve the current follow-up before scheduling another.")
            values = dict(contact_id=contact.id, channel=body.channel, status="scheduled", due_at=to_text(due),
                          updated_at=to_text(self.now()), revision=prior.revision + 1 if prior else 1,
                          gmail_message_id=body.gmail_message_id if body.channel == "gmail" else None,
                          draft_body=None, error_code=None)
            stmt = sqlite_insert(F).values(job_id=job_id, **values)
            conn.execute(stmt.on_conflict_do_update(index_elements=[F.c.job_id], set_=values))
            conn.execute(update(J).where(J.c.job_id == job_id).values(follow_up_due=due.date().isoformat()))
            self._event(conn, job_id, "scheduled")
            return _view(conn.execute(select(F).where(F.c.job_id == job_id)).one())

    def act(self, job_id: str, action: FollowUpState) -> FollowUp:
        with write_transaction(self.engine) as conn:
            row = conn.execute(select(F).where(F.c.job_id == job_id)).first()
            if row is None:
                raise NotFoundError(job_id)
            allowed = {
                "sent": {"draft_ready", "delivery_unknown"},
                "replied": {*OPEN, "sent", "failed", "delivery_unknown"},
                "cancelled": {*OPEN, "failed", "delivery_unknown"},
            }
            if row.status != action:
                if row.status not in allowed.get(action, set()):
                    raise ConflictError("The follow-up changed. Refresh the job and try again.")
                self._set(conn, row, action, error_code=None)
            return _view(conn.execute(select(F).where(F.c.job_id == job_id)).one())

    def claim_due(self) -> Work | None:
        now = self.now()
        with read_connection(self.engine) as conn:
            candidates = select(F).where(
                ((F.c.status == "scheduled") & (F.c.due_at <= to_text(now)))
                | (F.c.status.in_(IN_PROGRESS) & (F.c.updated_at <= to_text(now - TRANSITION_TIMEOUT)))
            ).order_by(F.c.due_at).limit(1)
            if conn.execute(candidates).first() is None:
                return None
        with write_transaction(self.engine) as conn:
            row = conn.execute(candidates).first()
            if row is None:
                return None
            if row.status in IN_PROGRESS:
                state = "delivery_unknown" if row.status == "sending" else "failed"
                self._set(conn, row, state, error_code="worker_interrupted")
                return None
            job_status = conn.execute(select(J.c.status).where(J.c.job_id == row.job_id)).scalar()
            if job_status != "Applied":
                self._set(conn, row, "cancelled", error_code="application_status_changed")
                return None
            self._set(conn, row, "drafting")
            return Work(_view(row), row.revision, row.gmail_message_id)

    def transition(self, work: Work, expected: FollowUpState, state: FollowUpState, **values) -> bool:
        jid = work.followup.job_id
        with write_transaction(self.engine) as conn:
            row = conn.execute(select(F).where(F.c.job_id == jid, F.c.revision == work.revision,
                                              F.c.status == expected)).first()
            if row is None:
                return False
            if state in {"draft_ready", "sending"}:
                status = conn.execute(select(J.c.status).where(J.c.job_id == jid)).scalar()
                if status != "Applied" or row.contact_id is None:
                    self._set(conn, row, "cancelled", error_code="application_or_contact_changed")
                    return False
            self._set(conn, row, state, **values)
            return True

    def _set(self, conn, row, state: FollowUpState, **values) -> None:
        conn.execute(update(F).where(F.c.job_id == row.job_id).values(status=state, updated_at=to_text(self.now()), **values))
        if state not in OPEN:
            changes = {"follow_up_due": None}
            if state == "sent":
                now = to_text(self.now())
                changes["emailed_at" if row.channel == "gmail" else "linkedin_at"] = now
                conn.execute(update(C).where(C.c.id == row.contact_id).values(contacted_at=now))
            conn.execute(update(J).where(J.c.job_id == row.job_id).values(**changes))
        self._event(conn, row.job_id, state)

    def _event(self, conn, job_id: str, state: str) -> None:
        conn.execute(insert(E).values(ts=to_text(self.now()), action=f"follow_up.{state}", object_type="job",
                                      object_id=job_id))
