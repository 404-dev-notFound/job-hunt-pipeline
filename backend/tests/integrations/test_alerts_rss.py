from __future__ import annotations

from pathlib import Path

import httpx

from contracts import tables
from jhp.integrations.alerts_rss import AlertsRssSource, parse_feed
from jhp.integrations.safe_http import SafeFetcher
from jhp.integrations.store import InboxWriter

from .conftest import table_rows

SAMPLES = Path(__file__).parent / "samples"


def test_google_url_unwrapped_and_html_removed():
    postings = parse_feed((SAMPLES / "google_alerts.atom").read_bytes())
    first = postings[0]
    assert first.url == "https://jobs.example.com/acme/openings/1042"  # unwrapped, tracking dropped
    assert first.title == "Machine Learning Engineer" and first.company == "Acme Example Ltd"
    assert "<" not in first.description_text and "alert(1)" not in first.description_text
    assert "ranking" in first.description_text and first.origin == "alerts_rss" and first.posted_at.year == 2026


def test_insecure_and_unsafe_targets_are_dropped_and_missing_company_falls_back_to_host():
    postings = parse_feed((SAMPLES / "google_alerts.atom").read_bytes())
    assert [p.url for p in postings] == ["https://jobs.example.com/acme/openings/1042", "https://careers.example.org/jobs/77"]
    assert postings[1].title == "Staff Researcher" and postings[1].company == "careers.example.org"


def test_rss2_items():
    postings = parse_feed((SAMPLES / "rss2.xml").read_bytes())
    assert [(p.title, p.company, p.url) for p in postings] == [("Backend Developer", "Initech Sample", "https://jobs.example.net/b/9")]
    assert postings[0].description_text == "Python and Go"


def test_xml_entities_and_dtds_are_refused():
    assert parse_feed((SAMPLES / "xxe.xml").read_bytes()) == []
    assert parse_feed((SAMPLES / "laughs.xml").read_bytes()) == []
    assert parse_feed(b"not xml at all") == []
    assert parse_feed(b"") == []


def test_entry_cap_per_feed():
    entries = "".join(f'<entry><title>T{i} - Co</title><link href="https://jobs.example.com/{i}"/></entry>' for i in range(300))
    feed = f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()
    assert len(parse_feed(feed)) == 100


def _source(engine, clock, feeds_body: dict[str, bytes], status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        body = feeds_body.get(request.headers["host"] + request.url.path)
        return httpx.Response(status if body is not None else 404, content=body or b"")

    fetcher = SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(handler))
    return AlertsRssSource(fetcher, InboxWriter(engine, clock))


def test_poll_fetches_each_feed_queues_inbox_idempotently_and_reports_errors(engine, clock):
    feeds = ["https://www.google.com/alerts/feeds/1/2", "https://www.google.com/alerts/feeds/missing"]
    source = _source(engine, clock, {"www.google.com/alerts/feeds/1/2": (SAMPLES / "google_alerts.atom").read_bytes()})
    result = source.poll_into_inbox(feeds)
    assert result.queued == 2 and len(result.errors) == 1 and "feed 2" in result.errors[0]
    again = source.poll_into_inbox(feeds)
    assert again.queued == 0
    assert len(table_rows(engine, tables.inbox)) == 2


def test_poll_returns_postings_for_the_alerts_source_port(engine, clock):
    source = _source(engine, clock, {"www.google.com/alerts/feeds/1/2": (SAMPLES / "google_alerts.atom").read_bytes()})
    postings = source.poll(["https://www.google.com/alerts/feeds/1/2"])
    assert len(postings) == 2
