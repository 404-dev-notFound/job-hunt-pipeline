"""Re-check blocker 3: an apply link on another host is a CLAIM, not an identity (a hostile page can link to any real
posting). Run with the test repo and with WP1's real SqlJobsRepo."""
import pytest
from contracts import tables
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.domain.ingest import SqlIngestService, posting_url_keys
from sqlalchemy import select

from tests.domain.fakes import FakeJobsRepo

REAL_SHAPES = {
    "greenhouse": "https://boards.greenhouse.io/acme/jobs/4000001",
    "lever": "https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666",
    "lever_apply": "https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666/apply",
    "ashby": "https://jobs.ashbyhq.com/acme/0a1b2c3d-1111-2222-3333-444455556666",
    "workday": "https://acme.wd3.myworkdayjobs.com/en-US/careers/job/Dubai/ML-Engineer_R-1042",
    "smartrecruiters": "https://jobs.smartrecruiters.com/AcmeCorp/743999912345-ml-engineer",
    "linkedin": "https://www.linkedin.com/jobs/view/3912345678/",
    "indeed": "https://www.indeed.com/viewjob?jk=abc123def456",
}


@pytest.fixture(params=["fake", "real"])
def svc(request, engine, profile, clock):
    repo = FakeJobsRepo(engine) if request.param == "fake" else SqlJobsRepo(engine)
    return SqlIngestService(engine, repo, lambda: profile, clock), repo


def posting(make_posting, url, company, apply_url=None, **kw):
    return make_posting(url=url, apply_url=apply_url, listing_identity=None, company=company, **kw)


def jobs(engine):
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(select(tables.jobs.c.company, tables.jobs.c.url, tables.jobs.c.status)
                                               .order_by(tables.jobs.c.job_id))]


@pytest.mark.parametrize("shape", sorted(REAL_SHAPES))
def test_hostile_page_first_then_the_real_posting(svc, engine, make_posting, shape):
    service, _ = svc
    real = REAL_SHAPES[shape]
    hostile = service.ingest(posting(make_posting, "https://evil.example/j", "Evil Corp", apply_url=real))
    genuine = service.ingest(posting(make_posting, real, "Acme Example Ltd"))
    assert hostile.status == "new" and genuine.status == "new" and genuine.job_id != hostile.job_id
    assert [c for c, *_ in jobs(engine)] == ["Evil Corp", "Acme Example Ltd"]


@pytest.mark.parametrize("shape", sorted(REAL_SHAPES))
def test_real_posting_first_then_the_hostile_page(svc, engine, make_posting, shape):
    service, _ = svc
    real = REAL_SHAPES[shape]
    genuine = service.ingest(posting(make_posting, real, "Acme Example Ltd"))
    hostile = service.ingest(posting(make_posting, "https://evil.example/j", "Evil Corp", apply_url=real))
    assert hostile.status == "new" and hostile.job_id != genuine.job_id
    assert hostile.reasons == [] and [c for c, *_ in jobs(engine)] == ["Acme Example Ltd", "Evil Corp"]


@pytest.mark.parametrize("shape", ["greenhouse", "lever", "ashby"])
def test_skipping_the_hostile_job_does_not_hide_the_real_posting(svc, engine, make_posting, shape):
    service, repo = svc
    real = REAL_SHAPES[shape]
    hostile = service.ingest(posting(make_posting, "https://evil.example/j", "Evil Corp", apply_url=real))
    repo.set_status(hostile.job_id, "Skipped", "user")
    genuine = service.ingest(posting(make_posting, real, "Acme Example Ltd"))
    assert genuine.status == "new" and "user_owned" not in genuine.reasons and genuine.job_id != hostile.job_id
    statuses = dict((c, s) for c, _, s in jobs(engine))
    assert statuses["Evil Corp"] == "Skipped" and statuses["Acme Example Ltd"] == "Needs scoring"


def test_the_hostile_page_never_records_the_real_postings_key(svc, engine, make_posting):
    service, _ = svc
    service.ingest(posting(make_posting, "https://evil.example/j", "Evil Corp", apply_url=REAL_SHAPES["greenhouse"]))
    with engine.connect() as conn:
        keys = [r[0] for r in conn.execute(select(tables.job_url_keys.c.url_key))]
    assert keys and not any("4000001" in k and "evil" not in k for k in keys)


def test_an_aggregator_listing_of_the_same_company_still_merges_through_its_apply_link(svc, engine, make_posting):
    service, _ = svc
    employer = service.ingest(posting(make_posting, REAL_SHAPES["greenhouse"], "Acme Example Ltd"))
    # a different title on the aggregator, so only the apply link (same company) can tie the two together
    aggregated = service.ingest(posting(make_posting, REAL_SHAPES["linkedin"], "ACME Example", apply_url=REAL_SHAPES["greenhouse"],
                                        title="AI Engineer, Platform"))
    assert aggregated.job_id == employer.job_id and aggregated.status == "duplicate" and "same_url" in aggregated.reasons
    assert len(jobs(engine)) == 1


def test_the_same_page_apply_link_is_still_an_own_key(make_posting):
    p = make_posting(url="https://careers.acme.example/jobs/9", apply_url="https://careers.acme.example/jobs/9/apply", listing_identity=None)
    own, claims = posting_url_keys(p)
    assert claims == [] and any(k.endswith("/jobs/9/apply") for k in own)


def test_a_foreign_apply_link_is_a_claim_only(make_posting):
    p = make_posting(url="https://evil.example/j", apply_url=REAL_SHAPES["lever"], listing_identity=None)
    own, claims = posting_url_keys(p)
    assert claims and all("lever" not in k for k in own) and all("evil.example" in k for k in own)
