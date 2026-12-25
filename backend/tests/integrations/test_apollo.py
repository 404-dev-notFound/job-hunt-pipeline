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

KEY = "example-apollo-key"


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
    state = IntegrationsStore(service._svc.engine).get("apollo_state")
    assert state is None or (state.config["credits_today"] == 0 and state.config["credits_total"] == 0)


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


# ------------------------------------------------------------------------------------------------ races and persistence

def test_concurrent_reveals_cannot_overspend_the_day_cap(make_service, apollo):
    import threading
    import time

    original = apollo.handler

    def slow(request):
        if request.url.path.endswith("/people/match"):
            time.sleep(0.15)
        return original(request)

    apollo.handler = slow
    caps = ApolloCaps(credits_per_run=10, credits_per_day=1)
    outcomes = []

    def worker(job):
        service = make_service()
        try:
            outcomes.append(service.reveal(job, "p1", True, service.new_run(caps)))
        except ApolloStopped as error:
            outcomes.append(error)

    threads = [threading.Thread(target=worker, args=(f"J-000{i}",)) for i in range(1, 5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(apollo.enrich_calls()) == 1, "one credit allowed, one request made"
    assert sum(isinstance(o, int) for o in outcomes) == 1 and sum(isinstance(o, ApolloStopped) for o in outcomes) == 3


def test_call_windows_hold_across_service_instances(make_service, apollo):
    limits = ApolloLimits.from_dict({**ApolloLimits.default_dict(), "plans": {"free": {"per_minute": 5, "per_hour": 100, "per_day": 100}}})
    results = []
    for _ in range(8):  # a fresh instance per call, like one task handler per task
        try:
            make_service(limits).search_candidates("example.com")
            results.append("ok")
        except ApolloStopped:
            results.append("stopped")
    assert results == ["ok"] * 5 + ["stopped"] * 3
    assert len(apollo.calls) == 5


def test_the_cap_is_per_company_across_jobs(make_service, engine, apollo):
    from sqlalchemy import insert

    with engine.begin() as conn:
        for job in ("J-0001", "J-0002", "J-0003"):
            conn.execute(insert(tables.jobs).values(job_id=job, company_key="acme", status="Queued", created_at="2026-12-09T00:00:00Z"))
        conn.execute(insert(tables.jobs).values(job_id="J-0009", company_key="globex", status="Queued", created_at="2026-12-09T00:00:00Z"))
    service = make_service()
    budget = service.new_run(ApolloCaps())
    service.reveal("J-0001", "p1", True, budget)
    service.reveal("J-0002", "p3", True, budget)
    with pytest.raises(ApolloError, match="At most 2 contacts per company"):
        service.reveal("J-0003", "p4", True, budget)
    service.reveal("J-0009", "p1", True, budget)  # another company is unaffected
    assert len(apollo.enrich_calls()) == 3


def test_the_company_limit_in_the_message_comes_from_the_caps_not_a_constant(make_service):
    service = make_service()
    caps = ApolloCaps(max_per_company=1)
    budget = service.new_run(caps)
    service.reveal("J-0001", "p1", True, budget)
    with pytest.raises(ApolloError, match="At most 1 contacts per company"):
        service.reveal("J-0001", "p3", True, budget)


def test_a_failed_or_empty_reveal_gives_the_reserved_credit_back(make_service, apollo, engine):
    service = make_service()
    caps = ApolloCaps(credits_per_run=1, credits_per_day=1)
    budget = service.new_run(caps)
    apollo.enrich_status = 500
    with pytest.raises(ApolloError):
        service.reveal("J-0001", "p1", True, budget)
    state = IntegrationsStore(engine).get("apollo_state").config
    assert state["credits_today"] == 0 and state["companies"].get("job:J-0001", 0) == 0 and budget.spent == 0 and budget.reserved == 0
    apollo.enrich_status = 200
    apollo.email = ""
    service.reveal("J-0001", "p1", True, budget)  # found nothing: costs nothing
    assert IntegrationsStore(engine).get("apollo_state").config["credits_today"] == 0
    apollo.email = "sam@example.com"
    service.reveal("J-0001", "p3", True, budget)  # the single credit is still available
    assert IntegrationsStore(engine).get("apollo_state").config["credits_today"] == 1


# ------------------------------------------------------------------------------------------------ every reservation is settled

CAPS = ApolloCaps(credits_per_run=2, credits_per_day=2)


def stored(engine) -> dict:
    return IntegrationsStore(engine).get("apollo_state").config


def slots(engine, job="J-0001") -> int:
    return stored(engine)["companies"].get(f"job:{job}", 0)


def answer_with(monkeypatch, apollo, outcome) -> None:
    """Make the enrichment call fail with an exception or answer with a given response."""
    def handler(request):
        apollo.calls.append((request.url.path, {}, {}))
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(outcome.status_code, content=outcome.content)

    monkeypatch.setattr(apollo, "handler", handler)


def assert_settled(engine, budget, credits: int, job="J-0001") -> None:
    assert (budget.reserved, budget.spent) == (0, credits)
    assert stored(engine)["credits_today"] == credits and stored(engine)["credits_total"] == credits
    assert slots(engine, job) == 0 and stored(engine)["open"] == {}


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 422, 429, 500, 503])
def test_an_answered_error_gives_credit_and_slot_back(make_service, apollo, engine, status):
    service = make_service()
    budget = service.new_run(CAPS)
    apollo.enrich_status = status
    with pytest.raises(ApolloError):
        service.reveal("J-0001", "p1", True, budget)
    assert_settled(engine, budget, credits=0)


@pytest.mark.parametrize("resolver", [lambda host: [], lambda host: ["10.0.0.1"]], ids=["dns", "blocked"])
def test_a_request_that_was_never_sent_gives_credit_and_slot_back(make_service, apollo, engine, resolver):
    service = make_service()
    service._fetcher._resolve = resolver
    budget = service.new_run(CAPS)
    with pytest.raises(ApolloError):
        service.reveal("J-0001", "p1", True, budget)
    assert apollo.calls == []
    assert_settled(engine, budget, credits=0)


@pytest.mark.parametrize("outcome", [httpx.ConnectError("refused"), httpx.ConnectTimeout("no route")], ids=["refused", "no-route"])
def test_being_offline_costs_nothing(monkeypatch, make_service, apollo, engine, outcome):
    answer_with(monkeypatch, apollo, outcome)
    service = make_service()
    budget = service.new_run(CAPS)
    with pytest.raises(ApolloError, match="could not reach Apollo"):
        service.reveal("J-0001", "p1", True, budget)
    assert_settled(engine, budget, credits=0)


@pytest.mark.parametrize("outcome", [
    httpx.ReadTimeout("slow"), httpx.ReadError("reset"), httpx.Response(200, content=b"<html>"), httpx.Response(200, json=[1]),
    httpx.Response(200, json={"person": ["x"]}), httpx.Response(200, content=b"x" * 9_000_000)],
    ids=["timeout", "reset", "html", "list", "person-list", "too-large"])
def test_when_apollo_may_have_charged_the_credit_stays_counted_and_only_the_slot_is_freed(monkeypatch, make_service, apollo, engine, outcome):
    """The request went out and no usable answer came back. Refunding would let retries spend more than the user's cap."""
    answer_with(monkeypatch, apollo, outcome)
    service = make_service()
    budget = service.new_run(CAPS)
    for spent in (1, 2):
        with pytest.raises(ApolloError, match="may have been charged"):
            service.reveal("J-0001", "p1", True, budget)
        assert_settled(engine, budget, credits=spent)
    calls = len(apollo.calls)
    with pytest.raises(ApolloStopped, match="run"):
        service.reveal("J-0001", "p1", True, budget)
    with pytest.raises(ApolloStopped, match="day"):
        service.reveal("J-0001", "p1", True, service.new_run(CAPS))
    assert len(apollo.calls) == calls == 2


def test_a_contact_that_cannot_be_stored_frees_the_slot_but_keeps_the_spent_credit(make_service, apollo, contacts, engine):
    service = make_service()
    budget = service.new_run(CAPS)

    def full(*_args, **_kwargs):
        raise ValueError("MAX_CONTACTS")

    contacts.add = full
    with pytest.raises(ValueError, match="MAX_CONTACTS"):
        service.reveal("J-0001", "p1", True, budget)
    assert_settled(engine, budget, credits=1)


def test_a_job_that_is_full_is_refused_before_any_credit_is_spent(make_service, apollo, engine):
    from sqlalchemy import insert

    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status="Queued", created_at="2026-12-09T00:00:00Z"))
        for name in ("A Example", "B Example"):
            conn.execute(insert(tables.contacts).values(job_id="J-0001", name=name, source="manual", created_at="2026-12-09T00:00:00Z"))
    service = make_service()
    with pytest.raises(ApolloError, match="already has 2 contacts"):
        service.reveal("J-0001", "p1", True, service.new_run(CAPS))
    assert apollo.calls == []


def test_a_crash_between_reserve_and_settle_frees_the_slot_later_and_never_the_credit(make_service, engine, clock, apollo):
    service = make_service()
    for _ in range(2):  # the process died twice while a reveal was under way
        service._reserve("job:J-0001", service.new_run(CAPS), 2)
    with pytest.raises(ApolloError, match="per company"):
        service.reveal("J-0001", "p1", True, service.new_run(ApolloCaps()))
    clock.advance(minutes=11)
    service = make_service()
    assert service.reveal("J-0001", "p1", True, service.new_run(ApolloCaps())) == 1
    assert slots(engine) == 1 and stored(engine)["open"] == {} and stored(engine)["credits_today"] == 3


def test_a_settle_that_fails_hides_neither_the_error_nor_the_contact(make_service, apollo, engine, monkeypatch, clock):
    service = make_service()
    budget = service.new_run(CAPS)
    original = service._store.update_atomic
    monkeypatch.setattr(service, "_store", type("Busy", (), {
        "calls": 0,
        "update_atomic": lambda self, *a, **k: (setattr(self, "calls", self.calls + 1), original(*a, **k) if self.calls % 2 else self.busy())[1],
        "busy": lambda self: (_ for _ in ()).throw(RuntimeError("too much contention"))})())
    assert service.reveal("J-0001", "p1", True, budget) == 1
    apollo.enrich_status = 500
    with pytest.raises(ApolloError, match="500"):
        service.reveal("J-0001", "p3", True, budget)
    assert (budget.reserved, budget.spent) == (0, 1)


def test_a_refund_after_midnight_does_not_touch_the_new_days_counter(make_service, engine, clock):
    clock.advance(hours=13, minutes=55)  # 23:55
    service = make_service()
    old = service._reserve("job:J-0001", service.new_run(CAPS), 2)
    clock.advance(minutes=8)  # 00:03: the reservation is still open, the day counter started over
    fresh = service.new_run(CAPS)
    service._reserve("job:J-0002", fresh, 2)
    service._settle(old, service.new_run(CAPS), charged=False, stored=False)
    assert stored(engine)["credits_today"] == 1


def test_state_written_before_reservations_were_recorded_still_works(make_service, engine):
    IntegrationsStore(engine).put("apollo_state", {"day": "2026-12-09", "credits_today": 1, "credits_total": 4, "companies": {"job:J-0001": 1}},
                                  status="internal")
    service = make_service()
    service.reveal("J-0001", "p1", True, service.new_run(CAPS))
    assert stored(engine)["credits_today"] == 2 and stored(engine)["credits_total"] == 5 and slots(engine) == 2
