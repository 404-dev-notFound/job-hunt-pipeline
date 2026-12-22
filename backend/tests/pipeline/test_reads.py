import json

from sqlalchemy import insert

from contracts import tables
from jhp.pipeline.reads import SqlPipelineReads


def add_job(conn, job_id, status="Needs scoring", created="2026-12-09T05:00:00Z", **extra):
    conn.execute(insert(tables.jobs).values(job_id=job_id, status=status, created_at=created, company="Acme Example",
                                            role="ML Engineer", **extra))


def test_jobs_needing_scoring_orders_oldest_first_and_honours_limit(engine):
    with engine.begin() as conn:
        add_job(conn, "J-0002", created="2026-12-09T05:00:00Z")
        add_job(conn, "J-0001", created="2026-12-08T05:00:00Z")
        add_job(conn, "J-0003", status="Applied")
    reads = SqlPipelineReads(engine)
    assert reads.jobs_needing_scoring(10) == ["J-0001", "J-0002"]
    assert reads.jobs_needing_scoring(1) == ["J-0001"]
    assert reads.jobs_needing_scoring(0) == []


def test_job_view_contacts_and_documents(engine):
    with engine.begin() as conn:
        add_job(conn, "J-0001", status="Queued", url="https://jobs.example.com/1", score_5=4.4, cv_flag="tailored")
        conn.execute(insert(tables.contacts).values(job_id="J-0001", name="Pat Example", email="pat@example.com",
                                                    credit_used=1, created_at="2026-12-09T05:00:00Z"))
        conn.execute(insert(tables.documents).values(job_id="J-0001", kind="answers_md", path="applications/x/a.md",
                                                     sha256="a" * 64, created_at="2026-12-09T05:00:00Z"))
    reads = SqlPipelineReads(engine)
    view = reads.job_view("J-0001")
    assert (view.status, view.score_5, view.company) == ("Queued", 4.4, "Acme Example")
    assert reads.job_view("J-9999") is None and reads.job_status("J-9999") is None
    assert reads.contacts("J-0001")[0].email == "pat@example.com"
    assert reads.documents("J-0001")[0].kind == "answers_md"


def test_scan_sources_skips_disabled_retired_and_malformed(engine):
    def src(i, **kw):
        base = dict(id=i, provider="greenhouse", config=json.dumps({"entry": {"board": f"b{i}"}}), enabled=1,
                    retired=0, tier=0)
        base.update(kw)
        return base

    with engine.begin() as conn:
        conn.execute(insert(tables.sources), [
            src(1), src(2, enabled=0), src(3, retired=1), src(4, provider="Bad Provider!"), src(5, provider=None)])
    got = SqlPipelineReads(engine).scan_sources()
    assert [s.source_id for s in got] == [1] and got[0].entry == {"board": "b1"}
