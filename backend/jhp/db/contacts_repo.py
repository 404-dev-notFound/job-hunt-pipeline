"""ContactsRepo over `contacts` (contracts.ports.ContactsRepo). At most MAX_CONTACTS per job."""
from __future__ import annotations

from typing import Literal

from sqlalchemy import Engine, delete, func, insert, select, update

from contracts import tables
from contracts.api_models import Contact, ContactCreate
from contracts.models import MAX_CONTACTS
from jhp.db._time import parse_ts, to_text, utc_now
from jhp.db.engine import read_connection, write_transaction
from jhp.db.errors import ConflictError, NotFoundError

C = tables.contacts
MAX_SUBJECT = 200
MAX_BODY = 4000


def _to_contact(row) -> Contact:
    return Contact(
        id=row.id, job_id=row.job_id, name=row.name, title=row.title, email=row.email, email_status=row.email_status,
        linkedin_url=row.linkedin_url, source=row.source, credit_used=row.credit_used or 0,
        email_subject=row.email_subject, email_body=row.email_body, contacted_at=parse_ts(row.contacted_at),
        created_at=parse_ts(row.created_at))


class SqlContactsRepo:
    def __init__(self, engine: Engine, now=utc_now) -> None:
        self._engine = engine
        self._now = now

    def add(self, job_id: str, contact: ContactCreate, source: Literal["manual", "apollo"],
            apollo_person_id: str | None = None, credit_used: int = 0) -> int:
        with write_transaction(self._engine) as conn:
            if conn.execute(select(tables.jobs.c.job_id).where(tables.jobs.c.job_id == job_id)).first() is None:
                raise NotFoundError(job_id)
            if conn.execute(select(func.count()).select_from(C).where(C.c.job_id == job_id)).scalar_one() >= MAX_CONTACTS:
                raise ConflictError(f"a job can have at most {MAX_CONTACTS} contacts")
            result = conn.execute(insert(C).values(
                job_id=job_id, name=contact.name, title=contact.title, email=contact.email,
                linkedin_url=contact.linkedin_url, source=source, apollo_person_id=apollo_person_id,
                credit_used=credit_used, created_at=to_text(self._now())))
            return int(result.inserted_primary_key[0])

    def set_draft(self, contact_id: int, email_subject: str, email_body: str) -> None:
        if len(email_subject) > MAX_SUBJECT or len(email_body) > MAX_BODY:
            raise ValueError("draft is too long")
        with write_transaction(self._engine) as conn:
            if not conn.execute(update(C).where(C.c.id == contact_id).values(
                    email_subject=email_subject, email_body=email_body)).rowcount:
                raise NotFoundError(str(contact_id))

    def get(self, contact_id: int) -> Contact | None:
        with read_connection(self._engine) as conn:
            row = conn.execute(select(C).where(C.c.id == contact_id)).first()
        return _to_contact(row) if row else None

    def list_for_job(self, job_id: str) -> list[Contact]:
        with read_connection(self._engine) as conn:
            return [_to_contact(r) for r in conn.execute(select(C).where(C.c.job_id == job_id).order_by(C.c.id))]

    def delete(self, contact_id: int) -> None:
        with write_transaction(self._engine) as conn:
            if not conn.execute(delete(C).where(C.c.id == contact_id)).rowcount:
                raise NotFoundError(str(contact_id))
