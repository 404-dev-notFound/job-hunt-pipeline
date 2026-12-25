"""Trust order between two pages that name the same company: a page nobody vouches for cannot hold the company, title and
city of a real posting that comes later from the employer's own page. Test repo and WP1's real SqlJobsRepo."""
import pytest
from contracts import tables
from contracts.models import Profile
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.domain.employer import EMPLOYER, JOB_SITE, UNKNOWN, page_rank
from jhp.domain.ingest import SqlIngestService
from jhp.domain.normalize import company_key
from sqlalchemy import select

from tests.domain.fakes import FakeJobsRepo

FAKE = "https://evil.example/j"
REAL = "https://boards.greenhouse.io/acme/jobs/4000001"


@pytest.mark.parametrize(("url", "company", "rank"), [
    ("https://boards.greenhouse.io/acme/jobs/1", "Acme Inc", EMPLOYER),
    ("https://jobs.lever.co/acme-example/x", "Acme Example Ltd", EMPLOYER),
    ("https://jobs.smartrecruiters.com/AcmeCorp/743", "Acme", EMPLOYER),
    ("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x", "Acme", EMPLOYER),
    ("https://acme.bamboohr.com/careers/1", "Acme", EMPLOYER),
    ("https://careers.acme.com/jobs/1", "Acme Corp", EMPLOYER),
    ("https://www.acme.co.uk/jobs/1", "Acme", EMPLOYER),
    ("https://boards.greenhouse.io/evilcorp/jobs/9", "Acme", JOB_SITE),  # another tenant that names Acme
    ("https://boards.greenhouse.io/acme-evil/jobs/9", "Acme", JOB_SITE),
    ("https://www.linkedin.com/jobs/view/1", "Acme", JOB_SITE),
    ("https://ae.indeed.com/viewjob?jk=1", "Acme", JOB_SITE),
    ("https://evil.example/acme", "Acme", UNKNOWN),
    ("https://acme.evil.example/j", "Acme", UNKNOWN),  # a subdomain anyone can create
    ("https://acme-careers.example/j", "Acme", UNKNOWN),
    ("https://notgreenhouse.io/acme/jobs/1", "Acme", UNKNOWN),
    ("https://greenhouse.io.evil.example/acme/jobs/1", "Acme", UNKNOWN),
    ("https://[bad", "Acme", UNKNOWN), ("", "Acme", UNKNOWN), ("https://evil.example/", "", UNKNOWN),
    ("https://boards.greenhouse.io/x/jobs/1", "\u0421\u0431\u0435\u0440", JOB_SITE),  # nothing Latin to compare: no claim
])
def test_page_rank(url, company, rank):
    assert page_rank(url, company_key(company)) == rank


@pytest.fixture(params=["fake", "real"])
def svc(request, engine, profile, clock):
    repo = FakeJobsRepo(engine) if request.param == "fake" else SqlJobsRepo(engine)
    return SqlIngestService(engine, repo, lambda: profile, clock), repo


def page(make_posting, url, **kw):
    return make_posting(url=url, apply_url=None, listing_identity=None, company="Acme", **kw)


def jobs(engine):
    with engine.connect() as conn:
        return {r.job_id: (r.url, r.status, r.possible_duplicate_of) for r in conn.execute(select(tables.jobs))}


def test_the_employers_posting_gets_its_own_job_after_a_page_nobody_vouches_for(svc, engine, make_posting):
    service, _ = svc
    fake = service.ingest(page(make_posting, FAKE))
    real = service.ingest(page(make_posting, REAL))
    assert real.status == "new" and "possible_duplicate" in real.reasons
    assert jobs(engine)[real.job_id] == (REAL, "Needs scoring", fake.job_id)


def test_skipping_the_fake_does_not_hide_the_employers_posting(svc, engine, make_posting):
    service, repo = svc
    fake = service.ingest(page(make_posting, FAKE))
    repo.set_status(fake.job_id, "Skipped", "user")
    real = service.ingest(page(make_posting, REAL))
    assert real.status == "new" and real.job_id != fake.job_id and "user_owned" not in real.reasons
    assert jobs(engine)[fake.job_id][1] == "Skipped"


@pytest.mark.parametrize("status", ["Applied", "Interview", "Rejected", "Offer"])
def test_a_job_the_user_acted_on_still_blocks_a_second_application(svc, engine, make_posting, status):
    service, repo = svc
    first = service.ingest(page(make_posting, FAKE))
    repo.set_status(first.job_id, status, "user")
    again = service.ingest(page(make_posting, REAL))
    assert again.job_id == first.job_id and "user_owned" in again.reasons and len(jobs(engine)) == 1


def test_later_sightings_join_the_employers_job_not_the_fake_one(svc, engine, make_posting):
    service, _ = svc
    service.ingest(page(make_posting, FAKE))
    real = service.ingest(page(make_posting, REAL))
    listed = service.ingest(page(make_posting, "https://www.linkedin.com/jobs/view/3912345678/"))
    unknown = service.ingest(page(make_posting, "https://evil.example/other"))
    assert {listed.job_id, unknown.job_id} == {real.job_id} and len(jobs(engine)) == 2


@pytest.mark.parametrize("first", ["https://www.linkedin.com/jobs/view/3912345678/", "https://careers.acme.com/jobs/1"])
def test_a_job_site_or_the_employer_first_still_merges_into_one_job(svc, engine, make_posting, first):
    service, _ = svc
    assert service.ingest(page(make_posting, first)).job_id == service.ingest(page(make_posting, REAL)).job_id
    assert len(jobs(engine)) == 1


def test_an_imported_job_without_a_page_is_still_the_same_job(svc, engine, make_posting):
    service, _ = svc
    first = service.ingest(page(make_posting, FAKE))
    with engine.begin() as conn:
        conn.execute(tables.jobs.update().values(url=None))
    assert service.ingest(page(make_posting, REAL)).job_id == first.job_id


def test_a_filtered_posting_does_not_become_a_job_because_a_fake_exists(svc, engine, make_posting):
    service, _ = svc
    service.ingest(page(make_posting, FAKE, title="Machine Learning Engineer", location="Dubai", description_text="Python."))
    service._profile = lambda: Profile(target_titles=["accountant"], target_locations=["Dubai"])  # changed since
    result = service.ingest(page(make_posting, REAL, title="Machine Learning Engineer", location="Dubai"))
    assert result.status == "rejected" and result.job_id is None and len(jobs(engine)) == 1
