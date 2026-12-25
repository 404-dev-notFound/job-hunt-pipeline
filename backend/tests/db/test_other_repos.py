from datetime import UTC, datetime

import pytest

from contracts.api_models import ContactCreate, DocumentCreate
from contracts.models import TaskKind
from contracts.ports import JobSourceRef, JobUpsert
from jhp.db.contacts_repo import SqlContactsRepo
from jhp.db.documents_repo import SqlDocumentsRepo
from jhp.db.errors import ConflictError, NotFoundError
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.db.logs import EventLog, NetworkLog, TaskQueue

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


@pytest.fixture
def job(engine):
    SqlJobsRepo(engine, now=lambda: T0).create_or_merge(JobUpsert(
        merge_into=None, posting_id=None, origin="url", company="Example Corp", company_key="c", role="Engineer",
        role_key="r", url="https://example.com/1", url_keys=["k1"],
        source=JobSourceRef(source_id=None, label="x", url="https://example.com/1")))
    return "J-0001"


def test_contacts_add_limit_draft_delete(engine, job):
    repo = SqlContactsRepo(engine, now=lambda: T0)
    first = repo.add(job, ContactCreate(name="Pat Example", email="pat@example.com"), "manual")
    repo.add(job, ContactCreate(name="Sam Example"), "apollo", apollo_person_id="p1", credit_used=1)
    with pytest.raises(ConflictError):
        repo.add(job, ContactCreate(name="Third Person"), "manual")
    repo.set_draft(first, "Hello", "Body")
    contact = repo.get(first)
    assert contact.email_subject == "Hello" and contact.source == "manual" and contact.created_at == T0
    assert [c.name for c in repo.list_for_job(job)] == ["Pat Example", "Sam Example"]
    repo.delete(first)
    assert repo.get(first) is None
    repo.add(job, ContactCreate(name="Third Person"), "manual")  # a slot is free again


def test_contacts_errors(engine, job):
    repo = SqlContactsRepo(engine)
    with pytest.raises(NotFoundError):
        repo.add("J-0404", ContactCreate(name="X Person"), "manual")
    with pytest.raises(NotFoundError):
        repo.delete(99)
    with pytest.raises(NotFoundError):
        repo.set_draft(99, "s", "b")
    with pytest.raises(ValueError):
        repo.set_draft(1, "s" * 201, "b")


def test_documents_add_list_get(engine, job):
    repo = SqlDocumentsRepo(engine, now=lambda: T0)
    doc_id = repo.add(DocumentCreate(job_id=job, kind="tailored_tex", path="applications/J-0001/cv.tex",
                                     sha256="a" * 64, size=10, mime="application/x-tex"))
    repo.add(DocumentCreate(job_id=None, kind="export_zip", path="blobs/exports/e.zip", sha256="b" * 64, size=5, mime="application/zip"))
    listed = repo.list_for_job(job)
    assert [d.file_name for d in listed] == ["cv.tex"] and listed[0].id == doc_id
    assert repo.get(doc_id).path == "applications/J-0001/cv.tex"
    assert len(repo.all_for_export()) == 2
    with pytest.raises(NotFoundError):
        repo.list_for_job("J-0404")
    for kind, path in (("answers_md", "a.md"), ("tailored_pdf", "old.pdf"), ("tailored_tex", "new.tex"), ("tailored_pdf", "new.pdf")):
        repo.add(DocumentCreate(job_id=job, kind=kind, path=f"applications/J-0001/{path}", sha256="a" * 64, size=1, mime="text/plain"))
    assert [d.file_name for d in repo.list_for_job(job)] == ["new.pdf", "new.tex", "a.md"]  # the PDF is what the user applies with
    with pytest.raises(NotFoundError):
        repo.add(DocumentCreate(job_id="J-0404", kind="answers_md", path="a.md", sha256="c" * 64, size=1, mime="text/markdown"))


def test_task_queue_and_event_log(engine):
    queue = TaskQueue(engine, now=lambda: T0)
    task_id = queue.enqueue(TaskKind.EXPORT)
    assert task_id == 1
    with engine.connect() as conn:
        row = conn.exec_driver_sql("SELECT kind, payload, status FROM tasks").one()
    assert tuple(row) == ("export", "{}", "queued")
    with pytest.raises(ValueError):
        queue.enqueue(TaskKind.EXPORT, {"x": "y" * 70000})
    EventLog(engine, now=lambda: T0).append("secret.put", "secret", "apollo", {"by": "user"})
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT action, object_id FROM event_log").one() == ("secret.put", "apollo")


def test_network_log_lists_newest_first_and_skips_bad_rows(engine):
    log = NetworkLog(engine)
    log.append(datetime(2026, 12, 1, 1, tzinfo=UTC), "scanner", "boards.example.com", "job_source", "200", 10)
    log.append(datetime(2026, 12, 1, 2, tzinfo=UTC), "worker", "api.example.net", "ai", "200", 20)
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO network_log VALUES ('2026-12-01T03:00:00+00:00','worker','Bad Host/path?q=1','ai','200',1)")
    entries = log.list()
    assert [e.host for e in entries] == ["api.example.net", "boards.example.com"]
    assert log.list(before=datetime(2026, 12, 1, 2, tzinfo=UTC))[0].host == "boards.example.com"
    assert len(log.list(limit=3)) == 2
