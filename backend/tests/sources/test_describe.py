"""PostingDescriber: one job's page through the scanner, stored through the ingest guard, every request on the record."""
import json

import httpx
import pytest
from sqlalchemy import select

from contracts import tables
from contracts.models import FetchPostingResponse, NormalizedPosting, Profile
from jhp.domain.ingest import SqlIngestService
from jhp.integrations.paste import posting_from_text
from jhp.sources.describe import HOST_SPACING_S, PostingDescriber
from jhp.sources.scanner_client import HttpScannerClient, ScannerError
from tests.description_texts import ML_TEXT, WHOLE_PAGE
from tests.domain.fakes import FakeJobsRepo

ROLE = "Machine Learning Engineer"
BLANK = {"workplace": None, "apply_url": None, "posted_at": None, "closes_at": None, "listing_identity": None, "salary": None, "trust": None}


def answer(url, text=ML_TEXT, title=ROLE, flags=(), final_url=None):
    job = {"title": title, "url": final_url or url, "company": "Acme Example Ltd", "descriptionText": text, "descriptionHtmlRaw": None,
           "trust": {"score": 0.8, "flags": list(flags)}}
    meta = {"final_url": final_url or url, "robots": "allowed", "jsonld": False, "hosts": [{"host": "jobs.example.com", "status": "200", "bytes": 9}]}
    return FetchPostingResponse.model_validate({"job": job, "fetch_meta": meta})


class FakeScanner:
    def __init__(self):
        self.answers, self.calls = {}, []

    def fetch_posting(self, url):
        self.calls.append(url)
        found = self.answers.get(url) or answer(url)
        if isinstance(found, Exception):
            raise found
        return found


class Log(list):
    def record(self, *row):
        self.append(row)


@pytest.fixture
def world(engine):
    scanner, log, naps, now = FakeScanner(), Log(), [], [0.0]
    ingest = SqlIngestService(engine, FakeJobsRepo(engine), lambda: Profile(target_locations=["Dubai"]))
    describer = PostingDescriber(engine, scanner, ingest, log, sleep=naps.append, monotonic=lambda: now[0])
    describer.log, describer.naps, describer.now = log, naps, now
    return describer


def add_job(world, n=1, url=None, title=ROLE):
    url = url or f"https://jobs.example.com/job/{n}"
    result = world.ingest.ingest(NormalizedPosting(origin="scanner", source_id=1, source_label="x", title=title, company=f"Acme {n}", url=url,
                                                   location="Dubai", description_text="", **BLANK))
    return result.job_id, url


def stored(world, posting_id=1):
    with world.engine.connect() as conn:
        return conn.execute(select(tables.postings).where(tables.postings.c.id == posting_id)).one()


def outcome(result):
    return result.status, result.reason


def test_the_page_text_is_stored_and_every_request_is_logged(world):
    job_id, url = add_job(world)
    assert outcome(world.describe(job_id)) == ("described", None)
    assert stored(world).description_text == ML_TEXT
    assert world.log == [("scanner", "jobs.example.com", "job_source", "200", 9)]
    assert outcome(world.describe(job_id)) == ("described", None) and world.scanner.calls == [url]  # not fetched again


def test_a_whole_page_is_cut_to_the_posting_or_refused(world):
    job_id, url = add_job(world)
    world.scanner.answers[url] = answer(url, "We use cookies. " * 40, flags=["whole_page"])
    assert outcome(world.describe(job_id)) == ("unavailable", "no_description_found")
    assert json.loads(stored(world).guard_report)["description"] == {"status": "unavailable", "reason": "no_description_found"}
    world.scanner.answers[url] = answer(url, WHOLE_PAGE, flags=["whole_page"])
    assert world.describe(job_id).status == "described"
    assert stored(world).description_text.startswith(ROLE)


def test_a_link_that_now_leads_to_another_job_is_not_this_jobs_description(world):
    job_id, url = add_job(world)
    world.scanner.answers[url] = answer(url, title="Head Chef", final_url="https://jobs.example.com/job/77")
    assert outcome(world.describe(job_id)) == ("unavailable", "different_page")
    world.scanner.answers[url] = answer(url, title=f"{ROLE} (Dubai)", final_url="https://jobs.example.com/en/job/1")
    assert world.describe(job_id).status == "described"


def test_refusals_carry_the_scanners_reason_and_an_outage_carries_none(world):
    job_id, url = add_job(world)
    world.scanner.answers[url] = ScannerError("refused", "robots_disallowed")
    assert outcome(world.describe(job_id)) == ("unavailable", "robots_disallowed")
    assert world.log == [("scanner", "jobs.example.com", "job_source", "robots_disallowed", 0)]
    world.scanner.answers[url] = ScannerError("scanner unreachable (ConnectError)")
    assert outcome(world.describe(job_id)) == ("scanner_down", "scanner_unreachable")
    assert json.loads(stored(world).guard_report)["description"]["reason"] == "robots_disallowed"  # nothing new was learned


def test_one_host_is_asked_at_most_every_two_seconds(world):
    ids = [add_job(world, n)[0] for n in (1, 2)] + [add_job(world, 3, "https://careers.example.org/3")[0]]
    for job_id in ids:
        world.describe(job_id)
    assert world.naps == [HOST_SPACING_S]
    world.now[0] = 10.0
    world.describe(add_job(world, 4)[0])
    assert world.naps == [HOST_SPACING_S]


def test_a_job_without_a_page_makes_no_request(world):
    job_id = world.ingest.ingest(posting_from_text("Machine Learning Engineer at Acme Example\nShort text")).job_id
    assert outcome(world.describe(job_id)) == ("unavailable", "no_page")
    assert outcome(world.describe("J-9999")) == ("unavailable", "no_page")
    assert world.scanner.calls == []


def test_a_broken_network_log_does_not_lose_the_description(world):
    class Dead:
        def record(self, *_):
            raise RuntimeError("busy")

    world.netlog = Dead()
    assert world.describe(add_job(world)[0]).status == "described"


def test_text_pasted_without_a_link_is_adopted_by_the_job_it_was_matched_to(world):
    job_id, _ = add_job(world)
    pasted = world.ingest.ingest(posting_from_text(f"Title: {ROLE}\nCompany: Acme 1\nLocation: Dubai\n\n{ML_TEXT}"))
    assert pasted.job_id == job_id and stored(world).description_text == ""
    assert world.adopt_pasted() == 1 and "ranking models" in stored(world).description_text
    assert world.adopt_pasted() == 0


def test_another_page_that_names_the_same_job_is_never_adopted(world):
    job_id, _ = add_job(world)
    other = world.ingest.ingest(NormalizedPosting(origin="scanner", source_id=2, source_label="Pasted text", title=ROLE, company="Acme 1",
                                                  url="https://evil.example.net/1", location="Dubai", description_text=ML_TEXT, **BLANK))
    assert other.job_id == job_id
    assert world.adopt_pasted() == 0 and stored(world).description_text == ""


@pytest.mark.parametrize(("status", "body", "code"), [
    (403, {"error": "robots_disallowed", "fetch_meta": {}}, "robots_disallowed"), (502, {"error": "upstream_http_404"}, "upstream_http_404"),
    (422, {"error": "Not A Code!"}, None), (422, ["x"], None), (502, "<html>", None), (503, {"error": "busy"}, None), (401, {"error": "unauthorized"}, None),
])
def test_the_client_reads_the_reason_of_a_refusal(status, body, code):
    def reply(_request):
        return httpx.Response(status, json=body) if not isinstance(body, str) else httpx.Response(status, text=body)

    client = HttpScannerClient("http://scanner:8080", "a" * 64, transport=httpx.MockTransport(reply))
    with pytest.raises(ScannerError) as error:
        client.fetch_posting("https://jobs.example.com/1")
    assert error.value.code == code
