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


# ---- a shared job site: every employer has the same host, so the host proves nothing about an apply link --------------------

SHARED = {
    "lever": ("https://jobs.lever.co/evil/9f8e7d6c-aaaa-bbbb-cccc-ddddeeeeffff", REAL_SHAPES["lever_apply"]),
    "ashby": ("https://jobs.ashbyhq.com/evil/9f8e7d6c-aaaa-bbbb-cccc-ddddeeeeffff", REAL_SHAPES["ashby"]),
    "greenhouse": ("https://boards.greenhouse.io/evilcorp/jobs/9", REAL_SHAPES["greenhouse"]),
    "greenhouse_nested": ("https://boards.greenhouse.io/evilcorp/jobs/9", "https://boards.greenhouse.io/evilcorp/jobs/9/jobs/4000001"),
    "greenhouse_board_page": ("https://boards.greenhouse.io/evilcorp", "https://boards.greenhouse.io/evilcorp/jobs/4000001"),
    "smartrecruiters": ("https://jobs.smartrecruiters.com/EvilCorp/743999900000-x", REAL_SHAPES["smartrecruiters"]),
    "linkedin": ("https://www.linkedin.com/jobs/view/222", REAL_SHAPES["linkedin"]),
    "indeed": ("https://www.indeed.com/viewjob?jk=bbb222", REAL_SHAPES["indeed"]),
}


@pytest.mark.parametrize("site", sorted(SHARED))
def test_a_listing_on_a_shared_site_cannot_claim_another_listing_there(svc, engine, make_posting, site):
    service, repo = svc
    evil_page, real_apply = SHARED[site]
    real_page = REAL_SHAPES[site.split("_")[0]]
    hostile = service.ingest(posting(make_posting, evil_page, "Evil Corp", apply_url=real_apply))
    repo.set_status(hostile.job_id, "Skipped", "user")
    genuine = service.ingest(posting(make_posting, real_page, "Acme Example Ltd"))
    assert genuine.status == "new" and genuine.job_id != hostile.job_id  # the skipped listing does not hide the real one
    assert [c for c, *_ in jobs(engine)] == ["Evil Corp", "Acme Example Ltd"]


@pytest.mark.parametrize(("page", "apply_url"), [
    (REAL_SHAPES["lever"], REAL_SHAPES["lever_apply"]),
    (REAL_SHAPES["ashby"], REAL_SHAPES["ashby"] + "/application"),
    (REAL_SHAPES["greenhouse"], "https://boards.greenhouse.io/embed/job_app?token=4000001"),
    ("https://careers.acme.example/jobs/9", "https://careers.acme.example/jobs/9/apply?utm_source=x"),
])
def test_the_postings_own_apply_page_is_still_an_own_key(make_posting, page, apply_url):
    own, claims = posting_url_keys(posting(make_posting, page, "Acme", apply_url=apply_url))
    assert claims == [] and len(own) >= 2


@pytest.mark.parametrize(("page", "apply_url"), [
    ("https://jobs.example.com/", "https://jobs.example.com/acme/9"),  # a home page vouches for nothing below it
    ("https://jobs.example.com/view?id=1", "https://jobs.example.com/view?id=2"),
    ("https://jobs.example.com/evil/9", "https://jobs.example.com/evil/99"),  # a longer id, not a page below this one
])
def test_other_pages_of_the_same_host_are_claims(make_posting, page, apply_url):
    own, claims = posting_url_keys(posting(make_posting, page, "Evil Corp", apply_url=apply_url))
    assert claims and not set(claims) & set(own)
