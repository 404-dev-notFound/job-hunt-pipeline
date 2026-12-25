from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from contracts import tables
from contracts.fixtures import load_fixture
from contracts.models import FetchPostingResponse, TaskKind, parse_inbox_payload
from jhp.integrations.apollo import ApolloLimits
from jhp.integrations.safe_http import SafeFetcher
from jhp.integrations.store import IntegrationsStore, NetworkLog
from jhp.integrations.wiring import IntegrationServices
from jhp.worker.handlers import integrations as handlers
from jhp.worker.registry import TaskContext, TaskFailed, load_handlers

from .conftest import table_rows
from .fake_google import FakeGoogle, alert_mail
from .test_apollo import KEY, FakeApollo

ALLOWED = "jobalerts-noreply@linkedin.com"


class FakeScanner:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def fetch_posting(self, url):
        self.urls.append(url)
        return load_fixture("fetch_posting_response.json")


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def apollo():
    return FakeApollo()


@pytest.fixture
def ctx(engine, clock, secrets_store, settings_repo, google, apollo):
    services = IntegrationServices.create(engine, secrets_store, settings_repo, clock=clock)

    def fetcher_for(purpose: str) -> SafeFetcher:
        handler = apollo.handler if purpose == "apollo" else google.handler
        return SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(handler),
                           netlog=NetworkLog(engine, clock), purpose=purpose)

    return handlers.HandlerContext(services=services, fetcher_for=fetcher_for, scanner=FakeScanner(),
                                   apollo_limits=ApolloLimits.load_default())


def run(kind: str, payload: dict, ctx: handlers.HandlerContext, wired: bool = True):
    """Call a handler the way WP6's registry does: (TaskContext, payload)."""
    services = SimpleNamespace(integrations=ctx) if wired else SimpleNamespace()
    task_ctx = TaskContext(task_id=1, kind=kind, engine=ctx.services.engine, clock=ctx.services.clock.now, services=services)
    return handlers.HANDLERS[TaskKind(kind)](task_ctx, payload)


def test_every_task_kind_of_wp9_has_a_handler():
    assert set(handlers.HANDLERS) == {TaskKind.FETCH_URL, TaskKind.GMAIL_EXCHANGE, TaskKind.GMAIL_REVOKE, TaskKind.TEST_APOLLO}


def test_the_worker_registry_discovers_the_wp9_handlers():
    registry = load_handlers()
    assert all(kind in registry.handlers for kind in handlers.HANDLERS) and not [e for e in registry.errors if "integrations" in e]


def test_unwired_context_fails_the_task_with_a_code(ctx):
    with pytest.raises(TaskFailed) as caught:
        run("fetch_url", {"url": "https://jobs.example.com/a"}, ctx, wired=False)
    assert caught.value.code == "integrations_unavailable"


def test_fetch_url_goes_through_the_scanner_and_lands_in_inbox_with_hosts_logged(ctx, engine):
    result = run("fetch_url", {"url": "https://jobs.example.com/acme/openings/1042"}, ctx)
    assert result == {"queued": True, "origin": "url"}
    assert ctx.scanner.urls == ["https://jobs.example.com/acme/openings/1042"]
    row = table_rows(engine, tables.inbox)[0]
    posting = parse_inbox_payload(row["payload"])
    fixture = FetchPostingResponse.model_validate(load_fixture("fetch_posting_response.json").model_dump())
    assert posting.origin == "url" and posting.title == fixture.job.title and posting.description_text == fixture.job.descriptionText
    assert [r["host"] for r in table_rows(engine, tables.network_log)] == ["jobs.example.com"] * len(fixture.fetch_meta.hosts)
    again = run("fetch_url", {"url": "https://jobs.example.com/acme/openings/1042"}, ctx)
    assert again["queued"] is False and len(table_rows(engine, tables.inbox)) == 1


def test_fetch_url_rejects_bad_payloads_before_calling_the_scanner(ctx):
    for payload in ({}, {"url": "http://jobs.example.com/a"}, {"url": "https://127.0.0.1/x"}, {"url": 5}):
        with pytest.raises(handlers.IntegrationTaskError):
            run("fetch_url", payload, ctx)
    assert ctx.scanner.urls == []


def test_test_apollo_reports_status_without_the_key(ctx, apollo, secrets_store):
    secrets_store.put("apollo", KEY)
    result = run("test_apollo", {}, ctx)
    assert result == {"status": "ok", "http_status": 200, "detail": "Apollo accepted the key."}
    assert KEY not in json.dumps(result)
    assert apollo.enrich_calls() == []


def test_test_apollo_without_key_is_a_task_error(ctx):
    with pytest.raises(handlers.IntegrationTaskError, match="key"):
        run("test_apollo", {}, ctx)


def test_gmail_exchange_and_revoke_handlers(ctx, google, secrets_store, engine):
    from jhp.integrations.gmail import GmailIntegration

    secrets_store.put("gmail:client_id", google.client_id)
    secrets_store.put("gmail:client_secret", google.client_secret)
    IntegrationsStore(engine).put("gmail", {"name": "gmail", "enabled": True, "sender_allowlist": [ALLOWED]}, status="off")
    gmail = GmailIntegration(ctx.services)
    fields = google.begin_auth(gmail.start_authorization())
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    assert run("gmail_exchange", {"state_id": outcome.state_id}, ctx) == {"connected": True}
    assert secrets_store.get("gmail:refresh_token")
    google.add_message("m1", alert_mail(ALLOWED))
    assert handlers.poll_alerts(ctx).gmail_queued == 2
    google.add_message("m9", alert_mail(ALLOWED, sample="linkedin_alert.html", subject="again"))
    assert len(handlers.AlertsSourceImpl(ctx).poll()) == 2  # the AlertsSource port returns postings, queues nothing
    assert len(table_rows(engine, tables.inbox)) == 2
    assert run("gmail_revoke", {}, ctx) == {"disconnected": True}
    assert secrets_store.get("gmail:refresh_token") is None


def test_gmail_exchange_failure_is_a_task_error_with_a_code(ctx, google, secrets_store):
    secrets_store.put("gmail:client_id", google.client_id)
    secrets_store.put("gmail:client_secret", google.client_secret)
    with pytest.raises(handlers.IntegrationTaskError) as caught:
        run("gmail_exchange", {"state_id": "0" * 64}, ctx)
    assert caught.value.code == "gmail_error"


def test_poll_alerts_reads_rss_feeds_and_skips_gmail_when_disconnected(ctx, engine):
    IntegrationsStore(engine).put("alerts", {"name": "alerts", "enabled": True, "feeds": ["https://www.google.com/alerts/feeds/1/2"]},
                                  status="ok")
    result = handlers.poll_alerts(ctx)
    assert result.gmail_queued == 0 and result.rss_errors  # fake Google answers 401 for the feed: reported, not raised
    IntegrationsStore(engine).put("alerts", {"name": "alerts", "enabled": False, "feeds": ["https://www.google.com/alerts/feeds/1/2"]},
                                  status="off")
    assert handlers.poll_alerts(ctx).rss_errors == []


def test_gmail_postings_beyond_the_alerts_step_limit_are_queued_not_dropped(ctx, google, secrets_store, engine, monkeypatch):
    from jhp.integrations.gmail import GmailIntegration
    from jhp.pipeline.discover import MAX_ALERT_POSTINGS

    assert handlers.ALERTS_STEP_LIMIT == MAX_ALERT_POSTINGS
    posting = load_fixture("normalized_posting.json")
    found = [posting.model_copy(update={"url": f"https://jobs.example.com/{n}"}) for n in range(MAX_ALERT_POSTINGS + 30)]

    def read(self, deliver=None):
        deliver(found)
        return found, None

    monkeypatch.setattr(GmailIntegration, "read_new_postings", read)
    returned = handlers.AlertsSourceImpl(ctx).poll()
    assert returned == found[:MAX_ALERT_POSTINGS]
    queued = [parse_inbox_payload(r["payload"]).url for r in table_rows(engine, tables.inbox)]
    assert queued == [p.url for p in found[MAX_ALERT_POSTINGS:]]
