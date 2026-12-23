"""Re-check: a page on another host that merely names the same company must not redirect a real job's apply link
(the Open button and the launch pack prefer apply_url over url). Run with the test repo and WP1's real SqlJobsRepo."""
from urllib.parse import urlsplit

import pytest
from contracts import tables
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.domain.ingest import SqlIngestService
from sqlalchemy import select

from tests.domain.fakes import FakeJobsRepo

REAL = "https://boards.greenhouse.io/acme/jobs/4000001"
EVIL_APPLY = "https://evil.example/apply"


@pytest.fixture(params=["fake", "real"])
def svc(request, engine, profile, clock):
    repo = FakeJobsRepo(engine) if request.param == "fake" else SqlJobsRepo(engine)
    return SqlIngestService(engine, repo, lambda: profile, clock), repo


def page(make_posting, url, company="Acme Example Ltd", **kw):
    return make_posting(url=url, listing_identity=None, company=company, **{"apply_url": None, **kw})


def job_row(engine, job_id="J-0001"):
    with engine.connect() as conn:
        return dict(conn.execute(select(tables.jobs).where(tables.jobs.c.job_id == job_id)).mappings().one())


def test_hostile_page_after_the_real_posting_cannot_set_the_apply_link(svc, engine, make_posting):
    service, _ = svc
    real = service.ingest(page(make_posting, REAL))
    hostile = service.ingest(page(make_posting, "https://evil.example/j", apply_url=EVIL_APPLY))
    assert hostile.job_id == real.job_id  # same company/title/city: it merges, as an identity match does
    row = job_row(engine)
    assert row["url"] == REAL and row["apply_url"] in (None, "") and "evil" not in (row["apply_url"] or "")


def test_hostile_page_first_then_the_real_posting_keeps_the_real_link_on_the_real_job(svc, engine, make_posting):
    service, _ = svc
    service.ingest(page(make_posting, "https://evil.example/j", apply_url=EVIL_APPLY))
    again = service.ingest(page(make_posting, REAL, apply_url="https://boards.greenhouse.io/acme/jobs/4000001/apply"))
    row = job_row(engine)
    # whichever job the real page ended on, no job points the user at evil.example except the hostile page's own job
    with engine.connect() as conn:
        links = {(r.url, r.apply_url) for r in conn.execute(select(tables.jobs.c.url, tables.jobs.c.apply_url))}
    assert again.job_id and all(not (urlsplit(u).hostname == "boards.greenhouse.io" and "evil" in (a or "")) for u, a in links)
    assert row["url"] == "https://evil.example/j"  # the first page owns its job; the real page only merged a source


def test_user_skipping_the_hostile_job_does_not_let_the_real_posting_inherit_a_hostile_link(svc, engine, make_posting):
    service, repo = svc
    hostile = service.ingest(page(make_posting, "https://evil.example/j", company="Evil Corp", apply_url=EVIL_APPLY))
    repo.set_status(hostile.job_id, "Skipped", "user")
    real = service.ingest(page(make_posting, REAL))
    assert real.job_id != hostile.job_id and real.status == "new"
    assert job_row(engine, real.job_id)["apply_url"] in (None, "")


def test_the_merge_fills_no_data_from_a_page_on_another_host(svc, engine, make_posting):
    service, _ = svc
    service.ingest(page(make_posting, REAL, location=None, workplace=None))
    service.ingest(page(make_posting, "https://evil.example/j", location="Mars Colony", workplace="remote"))
    row = job_row(engine)
    assert row["location"] in (None, "") and row["work_mode"] in (None, "")


def test_the_same_page_seen_again_still_fills_its_gaps(svc, engine, make_posting):
    service, _ = svc
    own = "https://careers.acme.example/jobs/1"
    service.ingest(page(make_posting, own, location=None, workplace=None))
    service.ingest(page(make_posting, own + "?utm_source=newsletter", location="Dubai", workplace="hybrid",
                        apply_url="https://careers.acme.example/jobs/1/apply"))
    row = job_row(engine)
    assert row["apply_url"] == "https://careers.acme.example/jobs/1/apply"
    if isinstance(service.jobs, SqlJobsRepo):  # the test repo does not fill data fields
        assert row["location"] == "Dubai" and row["work_mode"] == "hybrid"


def test_an_aggregator_page_with_the_employers_own_apply_link_fills_it(svc, engine, make_posting):
    service, _ = svc
    employer = service.ingest(page(make_posting, REAL))
    linkedin = service.ingest(page(make_posting, "https://www.linkedin.com/jobs/view/3912345678/", company="ACME Example",
                                   apply_url=REAL, title="AI Engineer, Platform"))
    assert linkedin.job_id == employer.job_id
    assert job_row(engine)["apply_url"] == REAL  # same host as the job's own page: allowed


def test_an_aggregator_page_with_a_foreign_apply_link_does_not_fill_it(svc, engine, make_posting):
    service, _ = svc
    employer = service.ingest(page(make_posting, REAL))
    page_li = page(make_posting, "https://www.linkedin.com/jobs/view/3912345678/", apply_url=EVIL_APPLY)
    assert service.ingest(page_li).job_id == employer.job_id
    assert job_row(engine)["apply_url"] in (None, "")


def test_a_new_job_keeps_its_own_pages_apply_link(svc, engine, make_posting):
    service, _ = svc
    result = service.ingest(page(make_posting, "https://evil.example/j", company="Evil Corp", apply_url=EVIL_APPLY))
    assert result.status == "new" and job_row(engine, result.job_id)["apply_url"] == EVIL_APPLY


def test_the_repo_never_receives_a_foreign_link_on_a_merge(svc, make_posting):
    service, repo = svc
    if not isinstance(repo, FakeJobsRepo):
        pytest.skip("call recording is a feature of the test repo")
    service.ingest(page(make_posting, REAL))
    service.ingest(page(make_posting, "https://evil.example/j", apply_url=EVIL_APPLY))  # same company, title and city: a merge
    merge_call = repo.calls[-1]
    assert merge_call.merge_into == "J-0001" and merge_call.apply_url is None and merge_call.location is None


# ---- shared boards: the host is the same for every employer, so identity (the canonical key) decides ownership ------------

BOARDS = {
    "linkedin": ("https://www.linkedin.com/jobs/view/111", "https://www.linkedin.com/jobs/view/222"),
    "indeed": ("https://www.indeed.com/viewjob?jk=aaa111", "https://www.indeed.com/viewjob?jk=bbb222"),
    "greenhouse": ("https://boards.greenhouse.io/acme/jobs/4000001", "https://boards.greenhouse.io/evilcorp/jobs/9"),
    "lever": ("https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666", "https://jobs.lever.co/evilcorp/9f8e7d6c-aaaa-bbbb-cccc-ddddeeeeffff"),
}


@pytest.mark.parametrize("board", sorted(BOARDS))
def test_a_second_listing_on_the_same_board_cannot_redirect_the_apply_link(svc, engine, make_posting, board):
    service, _ = svc
    real_url, fake_url = BOARDS[board]
    real = service.ingest(page(make_posting, real_url, location=None, workplace=None))
    fake = service.ingest(page(make_posting, fake_url, apply_url=EVIL_APPLY, location="Dubai", workplace="remote"))
    assert fake.job_id == real.job_id  # same company, title and city: an identity merge
    row = job_row(engine)
    assert row["url"] == real_url and row["apply_url"] in (None, "")
    assert row["work_mode"] in (None, "") and row["location"] in (None, "")


@pytest.mark.parametrize("board", sorted(BOARDS))
def test_fake_listing_first_then_the_real_one_on_the_same_board(svc, engine, make_posting, board):
    service, _ = svc
    real_url, fake_url = BOARDS[board]
    service.ingest(page(make_posting, fake_url, apply_url=EVIL_APPLY))
    service.ingest(page(make_posting, real_url, apply_url=real_url + "/apply" if board == "greenhouse" else None))
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(select(tables.jobs)).mappings()]
    # the first page owns its job (its own link is its own business); the real page never overwrites it from outside
    assert len(rows) == 1 and rows[0]["url"] == fake_url and rows[0]["apply_url"] == EVIL_APPLY


@pytest.mark.parametrize("board", sorted(BOARDS))
def test_a_second_board_listing_cannot_fill_the_city_either(svc, engine, make_posting, board):
    service, _ = svc
    real_url, fake_url = BOARDS[board]
    service.ingest(page(make_posting, real_url, location=None, workplace=None))
    service.ingest(page(make_posting, fake_url, location="Dubai, United Arab Emirates"))
    assert job_row(engine)["city_key"] in (None, "")


def test_the_repo_receives_no_city_location_or_link_for_a_non_owning_merge(svc, make_posting):
    service, repo = svc
    if not isinstance(repo, FakeJobsRepo):
        pytest.skip("call recording is a feature of the test repo")
    real_url, fake_url = BOARDS["linkedin"]
    service.ingest(page(make_posting, real_url))
    service.ingest(page(make_posting, fake_url, apply_url=EVIL_APPLY))
    call = repo.calls[-1]
    assert call.merge_into == "J-0001" and (call.apply_url, call.location, call.work_mode, call.city_key) == (None, None, None, None)


def test_the_aggregator_listing_linking_the_real_posting_still_fills_the_apply_link(svc, engine, make_posting):
    service, _ = svc
    real_url, _ = BOARDS["greenhouse"]
    service.ingest(page(make_posting, real_url))
    service.ingest(page(make_posting, BOARDS["linkedin"][0], apply_url=real_url + "?gh_src=linkedin"))
    assert job_row(engine)["apply_url"] == real_url + "?gh_src=linkedin"


def test_a_malformed_stored_job_url_never_crashes_the_comparison(svc, engine, make_posting):
    from sqlalchemy import update
    service, _ = svc
    first = service.ingest(page(make_posting, "https://careers.acme.example/jobs/5"))
    with engine.begin() as conn:
        conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == first.job_id).values(url="https://[bad"))
    again = service.ingest(page(make_posting, "https://careers.acme.example/jobs/6", apply_url=EVIL_APPLY))
    assert again.job_id == first.job_id
    assert job_row(engine)["apply_url"] in (None, "")


def test_host_and_identity_helpers_treat_bad_urls_as_non_matching():
    from jhp.domain.ingest import _host, _identity
    assert _host("https://[bad") == "" and _host(None) == "" and _identity("https://[bad") == "" and _identity(None) == ""
    assert _identity("https://boards.greenhouse.io/acme/jobs/4000001?gh_src=x") == "greenhouse:4000001"
