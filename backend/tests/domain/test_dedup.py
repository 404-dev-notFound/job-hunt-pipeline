import time
from datetime import date

import pytest

from tests.security.timing import limit
from jhp.domain.dedup import (
    Candidate,
    KnownJob,
    Sighting,
    find_match,
    is_distinct_requisition,
    is_repost,
    requisition_ids,
    singular_tokens,
    source_host,
)
from jhp.domain.normalize import city_key, company_key, role_key


class MemoryIndex:
    def __init__(self, jobs=(), url_keys=None):
        self.jobs = list(jobs)
        self.url_keys = url_keys or {}

    def find_by_url_keys(self, keys):
        for key in keys:
            if key in self.url_keys:
                return next(j for j in self.jobs if j.job_id == self.url_keys[key])
        return None

    def jobs_for_company(self, ckey):
        return [j for j in self.jobs if j.company_key == ckey]


def known(job_id, company, role, location="Dubai", status="Needs scoring", reqs=()):
    return KnownJob(job_id, status, company_key(company), role_key(role), role, city_key(location), frozenset(reqs))


def cand(company, role, location="Dubai", urls=("k1",), reqs=()):
    return Candidate(company_key(company), role_key(role), role, city_key(location), urls, frozenset(reqs))


def test_url_key_is_the_strongest_match():
    job = known("J-0001", "Acme Ltd", "ML Engineer")
    index = MemoryIndex([job], {"linkedin.com:1": "J-0001"})
    match = find_match(cand("Totally Other", "Chef", urls=("x", "linkedin.com:1")), index)
    assert match.mode == "exact" and match.job == job


@pytest.mark.parametrize(
    ("company", "role", "mode"),
    [
        ("ACME Ltd.", "Machine Learning Engineer", "exact"),
        ("Acme", "ML Engineers", "fuzzy"),
        ("Acme", "Senior ML Engineer (Dubai)", "none"),
        ("Other Co", "ML Engineer", "none"),
    ],
)
def test_identity_ladder(company, role, mode):
    job = known("J-0001", "Acme Ltd", "Machine Learning Engineer")
    assert find_match(cand(company, role, urls=("nokey",)), MemoryIndex([job])).mode == mode


def test_different_city_is_a_different_job():
    job = known("J-0001", "Acme", "ML Engineer", "Dubai")
    assert find_match(cand("Acme", "ML Engineer", "London"), MemoryIndex([job])).mode == "none"
    assert find_match(cand("Acme", "ML Engineer", ""), MemoryIndex([job])).mode == "exact"


def test_sibling_requisitions_are_never_merged():
    job = known("J-0001", "Acme", "ML Engineer", reqs=["REQ-1"])
    assert find_match(cand("Acme", "ML Engineer", reqs=["REQ-2"]), MemoryIndex([job])).mode == "none"
    assert find_match(cand("Acme", "ML Engineer", reqs=["REQ-1"]), MemoryIndex([job])).mode == "exact"
    assert find_match(cand("Acme", "ML Engineer"), MemoryIndex([job])).mode == "exact"


def test_near_match_needs_same_level_and_high_similarity():
    job = known("J-0001", "Acme", "Senior Machine Learning Engineer II")
    assert find_match(cand("Acme", "Senior Machine Learning Engineers III"), MemoryIndex([job])).mode in {"near", "none"}
    lead = known("J-0002", "Acme", "Lead Data Scientist")
    assert find_match(cand("Acme", "Junior Data Scientist"), MemoryIndex([lead])).mode == "none"


@pytest.mark.parametrize(
    ("text", "supplied", "expected"),
    [
        ("Requisition ID: R-20451", None, {"R-20451"}),
        ("Job ID 12345-ABC", None, {"12345-ABC"}),
        ("Ref: 99999", None, set()),  # purely numeric ids are too ambiguous
        ("nothing here", None, set()),
        ("whatever", " req-77 ", {"REQ-77"}),
        ("Req # JR-55012-2", None, {"JR-55012-2", "JR-55012"}),
    ],
)
def test_requisition_ids(text, supplied, expected):
    assert requisition_ids(supplied, text) == frozenset(expected)


def test_requisition_ids_reads_past_any_run_of_spaces_in_linear_time():
    started = time.perf_counter()
    assert requisition_ids(None, "req" + " " * 50_000 + "no digits here") == frozenset()
    assert requisition_ids(None, "Requisition" + " \n\u2003" * 5_000 + "ID: R-20451") == {"R-20451"}
    assert time.perf_counter() - started < limit(1.0)


def test_is_distinct_requisition():
    assert is_distinct_requisition(frozenset({"A1"}), frozenset({"B2"}))
    assert not is_distinct_requisition(frozenset({"A1"}), frozenset({"A1", "B2"}))
    assert not is_distinct_requisition(frozenset(), frozenset({"B2"}))


def test_singular_tokens():
    assert singular_tokens("engineers data") == frozenset({"engineer", "data"})


def sighting(url, day, role="ML Engineer", host=None):
    return Sighting(company_key("Acme"), role_key(role), url, date(2026, 12, day), host or source_host(url))


def test_repost_needs_two_urls_two_dates_and_a_span():
    first = sighting("https://jobs.example.com/a", 1)
    assert is_repost(sighting("https://jobs.example.com/b", 9), [first])
    assert not is_repost(sighting("https://jobs.example.com/b", 1), [first])  # concurrent opening
    assert not is_repost(sighting("https://jobs.example.com/a", 9), [first])  # same url
    assert not is_repost(sighting("https://other.example.com/b", 9), [first])  # other source = duplicate
    assert not is_repost(sighting("https://jobs.example.com/b", 9, role="Data Engineer"), [first])
    assert not is_repost(sighting("https://jobs.example.com/b", 9), [])


def test_repost_window():
    old = Sighting(company_key("Acme"), role_key("ML Engineer"), "https://jobs.example.com/a", date(2026, 1, 1), "jobs.example.com")
    new = Sighting(company_key("Acme"), role_key("ML Engineer"), "https://jobs.example.com/b", date(2026, 12, 9), "jobs.example.com")
    assert not is_repost(new, [old])
    assert is_repost(new, [old], window_days=400)
