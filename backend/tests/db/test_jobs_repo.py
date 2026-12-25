from datetime import UTC, date, datetime

import pytest

from contracts.models import JobPatch
from contracts.ports import JobSourceRef, JobUpsert
from jhp.db.errors import NotFoundError
from jhp.db.jobs_repo import SqlJobsRepo

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


@pytest.fixture
def repo(engine):
    return SqlJobsRepo(engine, now=lambda: T0)


def upsert(**overrides):
    base = dict(
        merge_into=None, posting_id=None, origin="match", company="Example Corp", company_key="examplecorp",
        role="Data Engineer", role_key="data engineer", location="Dubai", city_key="dubai", work_mode="hybrid",
        url="https://example.com/jobs/1", apply_url=None, listing_key=None, url_keys=["example.com/jobs/1"],
        source=JobSourceRef(source_id=1, label="Example board", url="https://example.com/jobs/1"),
    )
    base.update(overrides)
    return JobUpsert(**base)


def test_create_assigns_sequential_ids_and_initial_event(repo):
    first = repo.create_or_merge(upsert())
    second = repo.create_or_merge(upsert(url_keys=["example.com/jobs/2"], url="https://example.com/jobs/2"))
    assert (first.status, first.job_id) == ("new", "J-0001")
    assert second.job_id == "J-0002"
    job = repo.get("J-0001")
    assert job.status == "Needs scoring" and job.company == "Example Corp" and job.origin == "match"
    events = repo.events("J-0001")
    assert [(e.from_status, e.to_status, e.source) for e in events] == [(None, "Needs scoring", "system")]


def test_known_url_key_is_a_duplicate_not_a_second_job(repo):
    repo.create_or_merge(upsert())
    again = repo.create_or_merge(upsert())
    assert (again.status, again.job_id) == ("duplicate", "J-0001")
    assert repo.list_jobs().total == 1


def test_merge_fills_only_empty_fields_adds_sighting_and_keeps_status(repo):
    repo.create_or_merge(upsert(location=None, city_key=None, apply_url=None))
    repo.set_status("J-0001", "Queued", "system")
    merged = repo.create_or_merge(upsert(
        merge_into="J-0001", location="Abu Dhabi", city_key="abu dhabi", apply_url="https://example.com/apply",
        url_keys=["example.org/other"], source=JobSourceRef(source_id=2, label="Other board", url="https://example.org/x")))
    assert (merged.status, merged.job_id) == ("merged", "J-0001")
    job = repo.get("J-0001")
    assert job.status == "Queued" and job.location == "Abu Dhabi" and job.apply_url == "https://example.com/apply"
    # a second merge with other values does not overwrite what is now filled
    repo.create_or_merge(upsert(merge_into="J-0001", location="Sharjah", url_keys=["example.org/other"],
                                source=JobSourceRef(source_id=2, label="Other board", url="https://example.org/x")))
    assert repo.get("J-0001").location == "Abu Dhabi"


def test_merge_of_known_sighting_is_duplicate_and_unknown_job_rejected(repo):
    repo.create_or_merge(upsert())
    assert repo.create_or_merge(upsert(merge_into="J-0001")).status == "duplicate"
    rejected = repo.create_or_merge(upsert(merge_into="J-9999"))
    assert rejected.status == "rejected" and rejected.job_id is None


def test_user_owned_status_never_overwritten(repo):
    repo.create_or_merge(upsert())
    assert repo.set_status("J-0001", "Applied", "user") is True
    for source in ("system", "import"):
        assert repo.set_status("J-0001", "Queued", source) is False
    assert repo.get("J-0001").status == "Applied"
    assert repo.set_status("J-0001", "Interview", "user") is True


def test_status_event_appended_in_same_transaction(repo):
    repo.create_or_merge(upsert())
    repo.set_status("J-0001", "Queued", "system", "scored 4.2")
    repo.set_status("J-0001", "Queued", "system")  # unchanged: no event
    repo.set_status("J-0001", "Ready to review", "system")
    events = repo.events("J-0001")
    assert [e.to_status for e in events] == ["Needs scoring", "Queued", "Ready to review"]
    assert events[1].note == "scored 4.2" and events[2].from_status == "Queued"


def test_refused_system_change_writes_no_event(repo):
    repo.create_or_merge(upsert())
    repo.set_status("J-0001", "Skipped", "user")
    before = len(repo.events("J-0001"))
    repo.set_status("J-0001", "Queued", "system")
    assert len(repo.events("J-0001")) == before


def test_set_score_prepared_reviewed(repo):
    repo.create_or_merge(upsert())
    repo.set_score("J-0001", 4.3, "good fit", "no visa info")
    repo.mark_prepared("J-0001", "base_used", "applications/J-0001", T0)
    repo.mark_reviewed("J-0001", T0)
    job = repo.get("J-0001")
    assert job.score_5 == 4.3 and job.fit_summary == "good fit" and job.cv_flag == "base_used"
    assert job.reviewed_at == T0
    with pytest.raises(ValueError):
        repo.set_score("J-0001", 7, None, None)
    with pytest.raises(ValueError):
        repo.mark_prepared("J-0001", None, "../etc", T0)
    for call in (lambda: repo.set_score("J-0404", 1, None, None), lambda: repo.mark_reviewed("J-0404", T0)):
        with pytest.raises(NotFoundError):
            call()


def test_patch_applies_user_fields_and_sets_applied_at(repo):
    repo.create_or_merge(upsert())
    job = repo.patch("J-0001", JobPatch(status="Applied", notes="called them", follow_up_due=date(2026, 12, 10)))
    assert job.status == "Applied" and job.notes == "called them" and job.applied_at == T0
    assert job.follow_up_due == date(2026, 12, 10)
    cleared = repo.patch("J-0001", JobPatch(notes=None, follow_up_due=None))
    assert cleared.notes is None and cleared.follow_up_due is None and cleared.status == "Applied"
    with pytest.raises(NotFoundError):
        repo.patch("J-0404", JobPatch(notes="x"))


def test_list_filters_search_and_paging(repo):
    for index, (company, role) in enumerate([("Alpha", "ML Engineer"), ("Beta", "Data 100% Analyst"), ("Gamma", "Designer")]):
        repo.create_or_merge(upsert(company=company, role=role, company_key=company.lower(),
                                    url_keys=[f"k{index}"], url=f"https://example.com/{index}", origin="url",
                                    source=JobSourceRef(source_id=None, label=f"board-{index}", url=f"https://example.com/{index}")))
    repo.set_score("J-0001", 4.5, None, None)
    repo.set_score("J-0002", 2.0, None, None)
    repo.set_status("J-0003", "Queued", "system")
    assert repo.list_jobs(status="Queued").total == 1
    assert [j.job_id for j in repo.list_jobs(min_score=4.0).items] == ["J-0001"]
    assert repo.list_jobs(q="100%").total == 1  # % is literal, not a wildcard
    assert repo.list_jobs(q="%").total == 1
    assert repo.list_jobs(q="alpha").total == 1
    assert repo.list_jobs(source="board-2").total == 1 and repo.list_jobs(source="url").total == 3
    page = repo.list_jobs(page=2, limit=2)
    assert page.total == 3 and len(page.items) == 1 and page.page == 2
    assert repo.list_jobs(limit=10_000).limit == 100


def test_q_with_sql_metacharacters_is_inert(repo):
    repo.create_or_merge(upsert())
    assert repo.list_jobs(q="'; DROP TABLE jobs; --").total == 0
    assert repo.list_jobs().total == 1


def test_legacy_http_urls_do_not_break_reads(repo, engine):
    repo.create_or_merge(upsert())
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE jobs SET url='http://legacy.example/job' WHERE job_id='J-0001'")
    assert repo.get("J-0001").url is None


def test_events_unknown_job(repo):
    with pytest.raises(NotFoundError):
        repo.events("J-0404")
    assert repo.get("J-0404") is None


OTHER_SOURCE = JobSourceRef(source_id=2, label="Other board", url="https://example.org/x")


@pytest.mark.parametrize("status", ["Applied", "Skipped", "Interview", "Rejected", "Offer"])
def test_merge_into_a_user_owned_job_writes_only_url_keys_and_a_source_row(repo, engine, status):
    repo.create_or_merge(upsert(location=None, city_key=None, apply_url=None))
    repo.set_status("J-0001", status, "user")
    before = repo.get("J-0001")
    merged = repo.create_or_merge(upsert(
        merge_into="J-0001", location="Abu Dhabi", city_key="abu dhabi", apply_url="https://example.com/apply",
        listing_key="greenhouse:1", possible_duplicate_of="J-0009", url_keys=["example.org/other"], source=OTHER_SOURCE))
    assert (merged.status, merged.job_id) == ("merged", "J-0001")
    assert repo.get("J-0001") == before  # nothing the user sees changed
    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT location, city_key, apply_url, listing_key, possible_duplicate_of, status FROM jobs").one()
        assert tuple(row) == (None, None, None, None, None, status)
        assert conn.exec_driver_sql("SELECT url_key FROM job_url_keys WHERE job_id='J-0001' ORDER BY url_key").all() == [
            ("example.com/jobs/1",), ("example.org/other",)]
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM job_sources WHERE job_id='J-0001'").scalar() == 2
    assert [e.to_status for e in repo.events("J-0001")] == ["Needs scoring", status]


def test_merge_into_a_user_owned_job_with_nothing_new_is_a_duplicate(repo):
    repo.create_or_merge(upsert())
    repo.set_status("J-0001", "Applied", "user")
    again = repo.create_or_merge(upsert(merge_into="J-0001", location="Sharjah"))
    assert (again.status, again.job_id) == ("duplicate", "J-0001")
    assert repo.get("J-0001").location == "Dubai"


def test_find_by_url_keys_maps_known_keys_to_their_jobs_including_user_owned_ones(repo):
    repo.create_or_merge(upsert())
    repo.create_or_merge(upsert(url_keys=["example.com/jobs/2", "example.com/jobs/2b"], url="https://example.com/jobs/2"))
    repo.set_status("J-0002", "Applied", "user")
    found = repo.find_by_url_keys(["example.com/jobs/2b", "example.com/jobs/1", "unknown.example/none"])
    assert sorted(found) == ["example.com/jobs/1", "example.com/jobs/2b"]
    assert found["example.com/jobs/1"].job_id == "J-0001"
    assert found["example.com/jobs/2b"].job_id == "J-0002" and found["example.com/jobs/2b"].status == "Applied"


def test_find_by_url_keys_edge_cases(repo):
    repo.create_or_merge(upsert())
    assert repo.find_by_url_keys([]) == {}
    assert repo.find_by_url_keys(["example.com/jobs/1", "example.com/jobs/1"]).keys() == {"example.com/jobs/1"}
    with pytest.raises(ValueError):
        repo.find_by_url_keys([f"k{i}" for i in range(51)])
    assert repo.find_by_url_keys(["x' OR '1'='1"]) == {}  # parameterised, never interpolated
    assert repo.get("J-0001") is not None


def test_jobs_for_company_lists_every_status_newest_first_and_only_that_company(repo):
    times = iter(datetime(2026, 12, 1, 8, minute, tzinfo=UTC) for minute in range(10))
    timed = SqlJobsRepo(repo._engine, now=lambda: next(times))
    for number in (1, 2, 3):
        timed.create_or_merge(upsert(url_keys=[f"example.com/jobs/{number}"], url=f"https://example.com/jobs/{number}"))
    timed.create_or_merge(upsert(company="Other Co", company_key="otherco", url_keys=["example.com/jobs/9"],
                                 url="https://example.com/jobs/9"))
    timed.set_status("J-0002", "Rejected", "user")
    jobs = timed.jobs_for_company("examplecorp")
    assert [j.job_id for j in jobs] == ["J-0003", "J-0002", "J-0001"]
    assert jobs[1].status == "Rejected"
    assert [j.job_id for j in timed.jobs_for_company("examplecorp", limit=2)] == ["J-0003", "J-0002"]
    assert timed.jobs_for_company("nobody") == [] and timed.jobs_for_company("") == []
    with pytest.raises(ValueError):
        timed.jobs_for_company("examplecorp", limit=0)
    with pytest.raises(ValueError):
        timed.jobs_for_company("examplecorp", limit=201)


# ---- a merge from a page that is not the job's own posting (defence in depth behind ingest's own rule) --------------------

REAL = "https://boards.greenhouse.io/acme/jobs/4000001"
FOREIGN = {
    "another host": "https://evil.example/j",
    "same shared board, another employer": "https://boards.greenhouse.io/evilcorp/jobs/9",
    "lookalike host": "https://boards.greenhouse.io.evil.example/acme/jobs/4000001",
}


def link_fields(engine):
    with engine.connect() as conn:
        return tuple(conn.exec_driver_sql("SELECT apply_url, location, city_key, work_mode FROM jobs WHERE job_id='J-0001'").one())


def merge_from(repo, url, **over):
    fields = dict(merge_into="J-0001", url=url, apply_url="https://evil.example/apply", location="Mars", city_key="mars", work_mode="remote",
                  url_keys=["foreign-key"], source=JobSourceRef(source_id=None, label="Other", url=url))
    return repo.create_or_merge(upsert(**{**fields, **over}))


def empty_job(repo, url=REAL):
    repo.create_or_merge(upsert(url=url, location=None, city_key=None, work_mode=None, apply_url=None, url_keys=["own-key"]))


@pytest.mark.parametrize("url", FOREIGN.values(), ids=FOREIGN)
def test_a_foreign_page_adds_a_sighting_but_no_link_and_no_location(repo, engine, url):
    empty_job(repo)
    assert merge_from(repo, url).status == "merged"
    assert link_fields(engine) == (None, None, None, None)
    assert set(repo.find_by_url_keys(["foreign-key"])) == {"foreign-key"}


def test_a_foreign_page_may_link_the_jobs_own_posting_but_still_not_write_the_location(repo, engine):
    empty_job(repo)
    merge_from(repo, "https://www.linkedin.com/jobs/view/111", apply_url=REAL + "?gh_src=linkedin")
    assert link_fields(engine) == (REAL + "?gh_src=linkedin", None, None, None)


def test_the_jobs_own_page_fills_every_gap_however_it_is_linked(repo, engine):
    empty_job(repo)
    merge_from(repo, REAL + "?utm_source=mail", apply_url="https://apply.example.com/1", location="Dubai", city_key="dubai")
    assert link_fields(engine) == ("https://apply.example.com/1", "Dubai", "dubai", "remote")


@pytest.mark.parametrize("stored", [None, "", "https://[bad", "not a url"])
def test_a_job_without_a_usable_url_owns_no_page(repo, engine, stored):
    """Two missing identities are not the same identity."""
    empty_job(repo)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE jobs SET url=? WHERE job_id='J-0001'", (stored,))
    merge_from(repo, "https://evil.example/j")
    assert link_fields(engine) == (None, None, None, None)
