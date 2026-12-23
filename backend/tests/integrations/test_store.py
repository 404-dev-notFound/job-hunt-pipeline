from __future__ import annotations

import json

from contracts import tables
from contracts.fixtures import load_fixture
from contracts.models import parse_inbox_payload
from jhp.integrations.store import EventLog, InboxWriter, IntegrationsStore, NetworkLog, TaskQueue

from .conftest import table_rows


def test_integrations_store_round_trip(engine, clock):
    store = IntegrationsStore(engine, clock)
    assert store.get("alerts") is None
    store.put("alerts", {"enabled": True, "feeds": []}, status="ok")
    store.put("alerts", {"enabled": False, "feeds": []}, status="off")
    row = store.get("alerts")
    assert row.config == {"enabled": False, "feeds": []} and row.status == "off"
    store.delete("alerts")
    assert store.get("alerts") is None


def test_inbox_writer_is_idempotent_and_payload_is_the_contract(engine, clock):
    posting = load_fixture("normalized_posting.json")
    writer = InboxWriter(engine, clock)
    assert writer.add(posting, client_id="rss:abc") is True
    assert writer.add(posting, client_id="rss:abc") is False
    rows = table_rows(engine, tables.inbox)
    assert len(rows) == 1
    assert rows[0]["origin"] == posting.origin and rows[0]["processed_at"] is None
    assert parse_inbox_payload(rows[0]["payload"]) == posting
    assert rows[0]["client_id"] == "rss:abc"


def test_task_queue_inserts_queued_rows_only_with_allowed_columns(engine, clock):
    task_id = TaskQueue(engine, clock).enqueue("fetch_url", {"url": "https://jobs.example.com/a"})
    rows = table_rows(engine, tables.tasks)
    assert rows[0]["id"] == task_id and rows[0]["status"] == "queued"
    assert json.loads(rows[0]["payload"]) == {"url": "https://jobs.example.com/a"}


def test_network_log_stores_host_only(engine, clock):
    NetworkLog(engine, clock).add("rss", "www.google.com", "200", 1234)
    row = table_rows(engine, tables.network_log)[0]
    assert row["host"] == "www.google.com" and row["component"] == "worker" and row["purpose"] == "rss"


def test_event_log_appends(engine, clock):
    EventLog(engine, clock).add("ingest_token_created", "ingest_token", "3", {"client": "extension"})
    row = table_rows(engine, tables.event_log)[0]
    assert row["action"] == "ingest_token_created" and json.loads(row["meta"]) == {"client": "extension"}
