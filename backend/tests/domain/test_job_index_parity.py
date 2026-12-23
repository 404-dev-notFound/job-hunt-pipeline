"""WP3's SQL job index (which also needs role_key, city_key and the posting's requisition id) must agree with the
contract's JobsRepo read side (find_by_url_keys, jobs_for_company) on WHICH jobs match: the two are separate code
paths over the same tables, so a drift between them would silently change dedup."""
from datetime import UTC, datetime

import pytest
from contracts.ports import JobSourceRef, JobUpsert
from contracts.tables import create_test_engine

from jhp.db.jobs_repo import SqlJobsRepo
from jhp.domain.store import SqlJobIndex

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path):
    eng = create_test_engine(tmp_path / "app.sqlite")
    yield eng
    eng.dispose()


def _upsert(number, company_key="examplecorp", keys=None):
    return JobUpsert(
        merge_into=None, posting_id=None, origin="match", company="Example Corp", company_key=company_key,
        role=f"Role {number}", role_key=f"role {number}", location="Dubai", city_key="dubai", work_mode="hybrid",
        url=f"https://example.com/jobs/{number}", url_keys=keys or [f"example.com/jobs/{number}"],
        source=JobSourceRef(source_id=1, label="Example board", url=f"https://example.com/jobs/{number}"))


def test_url_key_matches_agree_with_the_contract_read_side(engine):
    repo = SqlJobsRepo(engine, now=lambda: T0)
    repo.create_or_merge(_upsert(1))
    repo.create_or_merge(_upsert(2, keys=["example.com/jobs/2", "example.com/other/2"]))
    repo.set_status("J-0002", "Applied", "user")
    index = SqlJobIndex(engine)
    for keys in (["example.com/jobs/1"], ["example.com/other/2"], ["nowhere.example/x", "example.com/jobs/2"],
                 ["example.com/jobs/2", "example.com/jobs/1"], ["nowhere.example/x"], []):
        by_repo = repo.find_by_url_keys(keys)
        known = index.find_by_url_keys(keys)
        if not by_repo:
            assert known is None
            continue
        assert known is not None and known.job_id == min(job.job_id for job in by_repo.values())  # lowest id wins
        assert known.status == by_repo[next(k for k, j in by_repo.items() if j.job_id == known.job_id)].status


def test_company_lists_agree_with_the_contract_read_side(engine):
    repo = SqlJobsRepo(engine, now=lambda: T0)
    for number in (1, 2, 3):
        repo.create_or_merge(_upsert(number))
    repo.create_or_merge(_upsert(9, company_key="otherco"))
    repo.set_status("J-0002", "Rejected", "user")
    index = SqlJobIndex(engine)
    for company in ("examplecorp", "otherco", "nobody"):
        assert {job.job_id for job in index.jobs_for_company(company)} == {job.job_id for job in repo.jobs_for_company(company)}
        assert {job.job_id: job.status for job in index.jobs_for_company(company)} == {
            job.job_id: job.status for job in repo.jobs_for_company(company)}
