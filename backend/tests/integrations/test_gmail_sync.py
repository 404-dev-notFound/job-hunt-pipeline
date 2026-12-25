"""Gmail sync position: temporary failures delay mail but never lose it, one bad message never blocks the others."""
from __future__ import annotations

import httpx
import pytest

from contracts import tables
from jhp.integrations.gmail import MAX_ATTEMPTS, GmailError, GmailIntegration, ReconnectNeeded
from jhp.integrations.gmail_cursor import RetryEntry, SyncCursor
from jhp.integrations.safe_http import SafeFetcher
from jhp.integrations.store import IntegrationsStore
from jhp.integrations.wiring import IntegrationServices

from .conftest import table_rows
from .fake_google import FakeGoogle, alert_mail
from .test_gmail import ALLOWED, connect

MESSAGE = "/gmail/v1/users/me/messages/"


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def sync(engine, clock, secrets_store, settings_repo, google) -> GmailIntegration:
    """A connected Gmail integration."""
    secrets_store.put("gmail:client_id", google.client_id)
    secrets_store.put("gmail:client_secret", google.client_secret)
    IntegrationsStore(engine, clock).put("gmail", {"name": "gmail", "enabled": True, "sender_allowlist": [ALLOWED]}, status="off")
    fetcher = SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(google.handler), max_bytes=64 * 1024)
    integration = GmailIntegration(IntegrationServices.create(engine, secrets_store, settings_repo, clock=clock), fetcher)
    connect(integration, google)
    integration.poll()  # an empty mailbox: the history position is known from here on
    google.requests.clear()
    return integration


def state(engine) -> dict:
    return IntegrationsStore(engine).get("gmail_state").config


def answer(outcome):
    """A canned failure: an exception to raise or an HTTP response."""
    if isinstance(outcome, Exception):
        raise outcome
    return httpx.Response(outcome, json={}) if isinstance(outcome, int) else outcome


def fail(google, outcome, path=MESSAGE):
    google.fail_with = lambda request: answer(outcome) if request.url.path.startswith(path) else None


def heal(google):
    google.fail_with = lambda request: None


def rate_limited_403():
    return httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": "userRateLimitExceeded"}]}})


TEMPORARY = [429, 500, 502, 503, httpx.ConnectError("down"), httpx.ReadTimeout("slow"), httpx.Response(200, content=b"<html>proxy</html>")]


# ------------------------------------------------------------------------------------------------ nothing is lost

@pytest.mark.parametrize("outcome", TEMPORARY)
def test_a_temporary_failure_on_a_message_delays_the_mail_and_does_not_drop_it(sync, google, engine, outcome):
    google.add_message("m1", alert_mail(ALLOWED))
    fail(google, outcome)
    first = sync.poll()
    assert first.queued == 0 and first.waiting == 1 and first.skipped == 0
    row = IntegrationsStore(engine).get("gmail")
    assert "1 message(s) will be read at the next check" in row.last_error
    heal(google)
    second = sync.poll()
    assert second.queued == 2 and second.messages_read == 1 and second.waiting == 0
    row = IntegrationsStore(engine).get("gmail")
    assert row.status == "ok" and row.last_error is None


@pytest.mark.parametrize("path", ["/gmail/v1/users/me/history", "/token"])
@pytest.mark.parametrize("outcome", TEMPORARY)
def test_a_temporary_failure_while_listing_keeps_the_old_position(sync, google, engine, path, outcome):
    google.add_message("m1", alert_mail(ALLOWED))
    before = state(engine)
    fail(google, outcome, path)
    with pytest.raises(GmailError):
        sync.poll()
    assert state(engine) == before
    row = IntegrationsStore(engine).get("gmail")
    assert row.status == "error" and row.last_error
    heal(google)
    assert sync.poll().queued == 2


@pytest.mark.parametrize("path", ["/gmail/v1/users/me/profile", "/gmail/v1/users/me/messages"])
def test_a_temporary_failure_during_a_full_sync_is_repeated_in_full(sync, google, engine, path):
    IntegrationsStore(engine).delete("gmail_state")
    google.add_message("m1", alert_mail(ALLOWED))
    fail(google, 503, path)
    with pytest.raises(GmailError):
        sync.poll()
    assert IntegrationsStore(engine).get("gmail_state") is None
    heal(google)
    assert sync.poll().queued == 2


def test_an_outage_of_any_length_uses_up_no_attempts_and_costs_few_requests(sync, google, engine):
    for n in range(10):
        google.add_message(f"m{n}", alert_mail(ALLOWED))
    fail(google, 503)
    for _ in range(MAX_ATTEMPTS * 3):
        google.requests.clear()
        assert sync.poll().skipped == 0
        assert sum(path.startswith(MESSAGE) for _, path in google.requests) <= 3, "a down service is not hammered"
    assert set(state(engine)["retry"].values()) <= {0}
    heal(google)
    assert sync.poll().messages_read == 10


@pytest.mark.parametrize("limited", [lambda: httpx.Response(429, json={}), rate_limited_403])
def test_a_rate_limit_stops_the_poll_at_once_and_the_rest_waits(sync, google, limited):
    for n in range(5):
        google.add_message(f"m{n}", alert_mail(ALLOWED))
    google.fail_with = lambda request: limited() if request.url.path == MESSAGE + "m2" else None
    first = sync.poll()
    assert first.messages_read == 2 and first.waiting == 3
    assert not any(path == MESSAGE + "m3" for _, path in google.requests)
    heal(google)
    assert sync.poll().messages_read == 3


# ------------------------------------------------------------------------------------------------ retries are bounded

def test_one_message_that_always_fails_blocks_nobody_and_is_given_up_after_a_bounded_number_of_tries(sync, google, engine):
    google.add_message("bad", alert_mail(ALLOWED))
    google.failing["bad"] = 500
    tries = 0
    for n in range(MAX_ATTEMPTS + 2):
        google.add_message(f"good{n}", alert_mail(ALLOWED))
        google.requests.clear()
        result = sync.poll()
        assert result.messages_read == 1, "the other mail is read in the same poll"
        tries += sum(path == MESSAGE + "bad" for _, path in google.requests)
        assert result.skipped == (1 if n == MAX_ATTEMPTS - 1 else 0)
    assert tries == MAX_ATTEMPTS and state(engine)["retry"] == {} and state(engine)["queue"] == []


def test_three_failing_messages_in_front_do_not_starve_the_mail_behind_them(sync, google):
    for name in ("bad1", "bad2", "bad3", "good"):
        google.add_message(name, alert_mail(ALLOWED))
    google.failing.update({"bad1": 500, "bad2": 500, "bad3": 500})
    assert sync.poll().messages_read == 0
    assert sync.poll().messages_read == 1


def test_an_oversized_mail_and_a_deleted_mail_are_not_retried(sync, google, engine):
    google.add_message("huge", alert_mail(ALLOWED, marker="x" * 100_000))
    google.add_message("gone", alert_mail(ALLOWED))
    del google.messages["gone"]
    google.add_message("fine", alert_mail(ALLOWED))
    result = sync.poll()
    assert result.messages_read == 1 and result.skipped == 1 and result.waiting == 0
    assert state(engine)["queue"] == [] and state(engine)["retry"] == {}


# ------------------------------------------------------------------------------------------------ position and delivery

def test_a_failing_delivery_keeps_the_position_so_the_mail_is_read_again(sync, google, engine):
    google.add_message("m1", alert_mail(ALLOWED))
    before = state(engine)

    def broken(_postings):
        raise RuntimeError("database is locked")

    with pytest.raises(RuntimeError):
        sync.read_new_postings(broken)
    assert state(engine) == before
    assert sync.poll().queued == 2 and len(table_rows(engine, tables.inbox)) == 2


def test_a_rejected_authorisation_in_the_middle_of_a_poll_keeps_the_position(sync, google, engine):
    for n in range(3):
        google.add_message(f"m{n}", alert_mail(ALLOWED))
    before = state(engine)
    google.failing["m1"] = 401
    with pytest.raises(ReconnectNeeded):
        sync.poll()
    assert state(engine) == before and IntegrationsStore(engine).get("gmail").status == "needs_reconnect"
    google.failing.clear()
    assert sync.poll().messages_read == 3


def test_a_disconnect_during_a_poll_leaves_no_sync_state_behind(sync, google, engine):
    google.add_message("m1", alert_mail(ALLOWED))

    def revoke_meanwhile(request):
        if request.url.path == MESSAGE + "m1" and "format=raw" in str(request.url):
            sync.revoke()
        return None

    google.fail_with = revoke_meanwhile
    assert sync.poll().queued == 0
    store = IntegrationsStore(engine)
    assert store.get("gmail_state") is None and store.get("gmail").status == "off" and table_rows(engine, tables.inbox) == []


def test_the_state_row_of_an_older_version_is_understood(sync, google, engine):
    google.add_message("m1", alert_mail(ALLOWED))
    IntegrationsStore(engine).put("gmail_state", {"history_id": "1000"}, status="internal")
    assert sync.poll().messages_read == 1


def test_a_malformed_state_row_is_cleaned_not_trusted():
    cursor = SyncCursor.from_config({"history_id": 7, "queue": ["ok1", "ok1", "../x", 5, None], "retry": {"r1": 2, "r2": "x", "a/b": 1, "r3": -1}})
    assert cursor == SyncCursor("7", ("ok1",), (RetryEntry("r1", 2),))
    assert SyncCursor.from_config({"queue": "abc", "retry": [1]}) == SyncCursor()
    assert SyncCursor.from_config(cursor.to_config()) == cursor
