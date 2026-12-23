"""Concurrency on the PRODUCTION engine (jhp.db.engine.create_db_engine: WAL, busy timeout, BEGIN IMMEDIATE writes).

The reviewer measured 208/240 failed updates, 76/160 failed token checks and 17/24 failed reveals when the
read-modify-write helpers used a deferred transaction. Every read-modify-write now takes the write lock first."""
from __future__ import annotations

import threading
from datetime import datetime, timezone

import httpx
import pytest

from contracts import tables
from contracts.ports import ApolloCaps
from jhp.db.engine import create_db_engine
from jhp.db.migrate import upgrade_database
from jhp.integrations.apollo import ApolloLimits, ApolloService
from jhp.integrations.safe_http import SafeFetcher
from jhp.integrations.store import InboxWriter, IntegrationsStore
from jhp.integrations.tokens import IngestTokenStore
from jhp.integrations.walls import WallLog
from jhp.integrations.wiring import IntegrationServices
from contracts.fixtures import load_fixture
from contracts.models import IngestEvent

from .conftest import FakeClock, FakeContactsRepo, FakeSecretStore, FakeSettingsRepo, table_rows
from .test_apollo import KEY, FakeApollo

THREADS = 8


@pytest.fixture
def prod_engine(tmp_path):
    engine = create_db_engine(tmp_path / "app.sqlite")
    upgrade_database(engine, tmp_path / "backups")
    yield engine
    engine.dispose()


def run_threads(target, count=THREADS):
    errors: list[BaseException] = []

    def guarded(index):
        try:
            target(index)
        except BaseException as error:  # collected and asserted empty below
            errors.append(error)

    threads = [threading.Thread(target=guarded, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


def test_240_concurrent_read_modify_writes_all_land(prod_engine):
    store = IntegrationsStore(prod_engine)

    def work(_):
        for _ in range(30):
            store.update_atomic("counter", lambda raw: {"n": int(raw.get("n", 0)) + 1})

    assert run_threads(work) == []
    assert store.get("counter").config["n"] == 240


def test_160_concurrent_token_checks_all_succeed(prod_engine):
    clock = FakeClock()
    tokens = IngestTokenStore(prod_engine, clock)
    issued = [tokens.issue(f"t{i}", "extension", None).token for i in range(4)]
    results: list[object] = []

    def work(index):
        for _ in range(20):
            results.append(tokens.authenticate(issued[index % 4]))

    assert run_threads(work) == []
    assert len(results) == 160 and all(r is not None for r in results)


def test_concurrent_token_issue_revoke_and_checks(prod_engine):
    tokens = IngestTokenStore(prod_engine, FakeClock())
    base = tokens.issue("base", "contrib", None)

    def work(index):
        for n in range(3):
            created = tokens.issue(f"t{index}-{n}", "extension", None)
            assert tokens.authenticate(created.token) is not None
            assert tokens.revoke(created.id) is True
            assert tokens.authenticate(base.token) is not None

    assert run_threads(work, count=4) == []


def test_concurrent_wall_events_and_inbox_writes(prod_engine):
    walls = WallLog(prod_engine, FakeClock())
    inbox = InboxWriter(prod_engine, FakeClock())
    posting = load_fixture("normalized_posting.json")
    event = IngestEvent(type="wall", source="linkedin", wall="login", url="https://www.linkedin.com/login",
                        at=datetime(2026, 12, 9, tzinfo=timezone.utc), evidence="x")

    def work(index):
        for n in range(10):
            walls.record(event)
            inbox.add(posting, f"c:{index}:{n}")

    assert run_threads(work) == []
    assert len(table_rows(prod_engine, tables.inbox)) == 80 and len(table_rows(prod_engine, tables.source_events)) == 80


def test_20_concurrent_reveals_all_succeed_and_every_contact_is_written(prod_engine):
    clock = FakeClock()
    secrets = FakeSecretStore()
    secrets.put("apollo", KEY)
    apollo = FakeApollo()
    contacts = FakeContactsRepo()
    contacts_lock = threading.Lock()
    original_add = contacts.add

    def safe_add(*args, **kwargs):
        with contacts_lock:
            return original_add(*args, **kwargs)

    contacts.add = safe_add
    services = IntegrationServices.create(prod_engine, secrets, FakeSettingsRepo(), clock=clock, contacts=contacts)

    def build():
        fetcher = SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(apollo.handler),
                              allowed_hosts=frozenset({"api.apollo.io"}))
        return ApolloService(services, fetcher, ApolloLimits.load_default())

    caps = ApolloCaps(credits_per_run=10, credits_per_day=20)

    def work(index):
        service = build()
        budget = service.new_run(caps)
        for n in range(4):
            service.reveal(f"J-{index:02d}{n}", "p1", True, budget)

    assert run_threads(work, count=5) == []
    state = IntegrationsStore(prod_engine).get("apollo_state").config
    assert len(contacts.rows) == 20 and state["credits_today"] == 20 and state["credits_total"] == 20
