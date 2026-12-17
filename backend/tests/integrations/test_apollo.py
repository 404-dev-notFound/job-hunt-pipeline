"""Apollo: search is free, every email reveal is an explicit confirmed action, caps and 402/429 stop the spending."""
from __future__ import annotations

import json
import httpx
import pytest

from contracts import tables
from contracts.ports import ApolloCaps
from jhp.integrations.apollo import (
    ApolloError, ApolloLimits, ApolloService, ApolloStopped,
)
from jhp.integrations.safe_http import SafeFetcher
from jhp.integrations.store import IntegrationsStore, NetworkLog
from jhp.integrations.wiring import IntegrationServices

from .conftest import FakeContactsRepo, table_rows

KEY = "apollo-key-fictional-123456"


class FakeApollo:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, dict]] = []
        self.search_status = 200
        self.enrich_status = 200
        self.retry_after: str | None = None
        self.email = "sam@example.com"

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.calls.append((request.url.path, body, dict(request.headers)))
        if request.url.path.endswith("/mixed_people/api_search"):
            if self.search_status != 200:
                return httpx.Response(self.search_status, json={"error": "x"}, headers=self._retry())
            return httpx.Response(200, json={"people": [
                {"id": "p1", "name": "Pat Example", "title": "Technical Recruiter", "has_email": True, "has_direct_phone": "Yes"},
                {"id": "p2", "name": "No Mail", "title": "Head of AI", "has_email": False},
                {"id": "p3", "name": "Sam Example", "title": "VP Engineering", "has_email": True},
                {"id": "p4", "name": "Lee Example", "title": "Engineer", "has_email": True},
            ]})
        if self.enrich_status != 200:
            return httpx.Response(self.enrich_status, json={"error": "x"}, headers=self._retry())
        return httpx.Response(200, json={"person": {
            "id": body["id"], "name": "Sam Example", "title": "VP Engineering", "email": self.email,
            "email_status": "verified", "linkedin_url": "https://www.linkedin.com/in/sam-example",
            "phone_numbers": [{"raw_number": "+000"}]}})

    def _retry(self) -> dict[str, str]:
        return {"retry-after": self.retry_after} if self.retry_after else {}

    def enrich_calls(self) -> list:
        return [c for c in self.calls if c[0].endswith("/people/match")]


@pytest.fixture
def apollo():
    return FakeApollo()


@pytest.fixture
def contacts():
    return FakeContactsRepo()


@pytest.fixture
def make_service(engine, clock, secrets_store, settings_repo, apollo, contacts):
    secrets_store.put("apollo", KEY)

    def build(limits: ApolloLimits | None = None) -> ApolloService:
        services = IntegrationServices.create(engine, secrets_store, settings_repo, clock=clock, contacts=contacts)
        fetcher = SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(apollo.handler),
                              allowed_hosts=frozenset({"api.apollo.io"}), netlog=NetworkLog(engine, clock), purpose="apollo")
        return ApolloService(services, fetcher, limits or ApolloLimits.load_default())

    return build


@pytest.fixture
def service(make_service):
    return make_service()


# ------------------------------------------------------------------------------------------------ no auto-spend

def test_search_and_contacts_for_never_spend_credits(service, apollo):
    candidates = service.search_candidates("example.com")
    assert [c.person_id for c in candidates] == ["p3", "p1", "p4"]
    assert service.contacts_for("J-0001", ApolloCaps()) == []
    assert apollo.enrich_calls() == []
    assert IntegrationsStore(service._svc.engine).get("apollo_state") is None


def test_search_ranks_priority_titles_first_filters_no_email_and_has_no_contact_data(service):
    candidates = service.search_candidates("example.com")
    ids = [c.person_id for c in candidates]
    assert "p2" not in ids  # has_email false: nothing to reveal
    assert ids.index("p3") < ids.index("p4") and ids.index("p1") < ids.index("p4")
    assert not any(hasattr(c, "email") or hasattr(c, "phone") for c in candidates)


def test_reveal_requires_explicit_confirmation(service, apollo):
    for flag in (False, None, "yes", 1):
        with pytest.raises(ApolloError, match="confirm"):
            service.reveal("J-0001", "p1", confirmed=flag, budget=service.new_run(ApolloCaps()))
    assert apollo.enrich_calls() == []


def test_reveal_sends_no_phone_flags_and_writes_the_contact_through_the_port(service, apollo, contacts):
    contact_id = service.reveal("J-0001", "p3", confirmed=True, budget=service.new_run(ApolloCaps()))
    path, body, headers = apollo.enrich_calls()[0]
    assert body == {"id": "p3", "reveal_personal_emails": False}
    assert "reveal_phone_number" not in body and "webhook_url" not in body
    assert headers["x-api-key"] == KEY and "?" not in path
    row = contacts.rows[0]
    assert contact_id == 1 and row["source"] == "apollo" and row["credit_used"] == 1 and row["apollo_person_id"] == "p3"
    assert row["contact"].email == "sam@example.com" and "phone" not in row["contact"].model_dump()


def test_no_email_found_costs_no_credit_and_stores_no_phone(service, apollo, contacts):
    apollo.email = ""
    service.reveal("J-0001", "p3", confirmed=True, budget=service.new_run(ApolloCaps()))
    assert contacts.rows[0]["credit_used"] == 0 and contacts.rows[0]["contact"].email is None


# ------------------------------------------------------------------------------------------------ caps

def test_per_run_cap(service, apollo):
    budget = service.new_run(ApolloCaps(credits_per_run=2, credits_per_day=20))
    service.reveal("J-0001", "p1", True, budget)
    service.reveal("J-0002", "p1", True, budget)
    with pytest.raises(ApolloStopped, match="run"):
        service.reveal("J-0003", "p1", True, budget)
    assert len(apollo.enrich_calls()) == 2


def test_per_day_cap_survives_a_restart_and_resets_next_day(make_service, apollo, clock):
    caps = ApolloCaps(credits_per_run=10, credits_per_day=2)
    first = make_service()
    first.reveal("J-0001", "p1", True, first.new_run(caps))
    first.reveal("J-0002", "p1", True, first.new_run(caps))
    second = make_service()  # a fresh process reads the stored counters
    with pytest.raises(ApolloStopped, match="day"):
        second.reveal("J-0003", "p1", True, second.new_run(caps))
    assert len(apollo.enrich_calls()) == 2
    clock.advance(days=1)
    second.reveal("J-0003", "p1", True, second.new_run(caps))
    assert len(apollo.enrich_calls()) == 3


def test_credit_counters_are_stored(service, engine):
    service.reveal("J-0001", "p1", True, service.new_run(ApolloCaps()))
    state = IntegrationsStore(engine).get("apollo_state").config
    assert state["credits_today"] == 1 and state["credits_total"] == 1 and state["day"] == "2026-12-09"


def test_at_most_two_contacts_per_company(service, apollo):
    budget = service.new_run(ApolloCaps())
    service.reveal("J-0001", "p1", True, budget)
    service.reveal("J-0001", "p3", True, budget)
    with pytest.raises(ApolloError, match="per company"):
        service.reveal("J-0001", "p4", True, budget)
    assert len(apollo.enrich_calls()) == 2


def test_caps_cannot_exceed_the_contract_maximums():
    with pytest.raises(ValueError):
        ApolloCaps(credits_per_run=11)
    with pytest.raises(ValueError):
        ApolloCaps(credits_per_day=21)


# ------------------------------------------------------------------------------------------------ stop on 402/429

def test_402_stops_the_run_and_makes_no_further_calls(service, apollo):
    apollo.enrich_status = 402
    budget = service.new_run(ApolloCaps())
    with pytest.raises(ApolloStopped, match="402|credits"):
        service.reveal("J-0001", "p1", True, budget)
    apollo.calls.clear()
    with pytest.raises(ApolloStopped):
        service.reveal("J-0002", "p1", True, budget)
    assert apollo.calls == []


def test_429_honours_retry_after_across_restarts(make_service, apollo, clock):
    apollo.enrich_status, apollo.retry_after = 429, "120"
    first = make_service()
    with pytest.raises(ApolloStopped):
        first.reveal("J-0001", "p1", True, first.new_run(ApolloCaps()))
    apollo.enrich_status = 200
    apollo.calls.clear()
    second = make_service()
    with pytest.raises(ApolloStopped, match="retry"):
        second.reveal("J-0001", "p1", True, second.new_run(ApolloCaps()))
    assert apollo.calls == []
    clock.advance(seconds=121)
    second.reveal("J-0001", "p1", True, second.new_run(ApolloCaps()))
    assert len(apollo.enrich_calls()) == 1


def test_local_rate_limit_comes_from_data(make_service, apollo):
    limits = ApolloLimits.from_dict({**ApolloLimits.default_dict(), "plans": {"free": {"per_minute": 2, "per_hour": 100, "per_day": 100}}})
    service = make_service(limits)
    service.search_candidates("a.example.com")
    service.search_candidates("b.example.com")
    with pytest.raises(ApolloStopped, match="rate"):
        service.search_candidates("c.example.com")
    assert len(apollo.calls) == 2


# ------------------------------------------------------------------------------------------------ key test, secrecy

@pytest.mark.parametrize("http_status,expected", [(200, "ok"), (401, "invalid_key"), (403, "org_not_allowed"),
                                                  (402, "no_credit"), (429, "rate_limited")])
def test_key_test_is_a_free_search_and_reports_the_real_status(service, apollo, secrets_store, http_status, expected):
    apollo.search_status = http_status
    outcome = service.test_key()
    assert outcome.status == expected and outcome.http_status == http_status
    assert secrets_store.statuses["apollo"][0] == expected
    assert apollo.enrich_calls() == [] and apollo.calls[0][1]["per_page"] == 1


def test_missing_key_is_an_error_not_a_call(engine, clock, secrets_store, settings_repo, apollo):
    services = IntegrationServices.create(engine, secrets_store, settings_repo, clock=clock)
    fetcher = SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(apollo.handler))
    with pytest.raises(ApolloError, match="key"):
        ApolloService(services, fetcher, ApolloLimits.load_default()).search_candidates("example.com")
    assert apollo.calls == []


def test_key_and_contact_data_never_reach_logs_or_tables_other_than_contacts(service, engine):
    service.reveal("J-0001", "p3", True, service.new_run(ApolloCaps()))
    dump = json.dumps({t.name: table_rows(engine, t) for t in (tables.integrations, tables.network_log, tables.event_log, tables.tasks)},
                      default=str)
    assert KEY not in dump and "sam@example.com" not in dump and "+000" not in dump
    assert all(r["host"] == "api.apollo.io" for r in table_rows(engine, tables.network_log))
