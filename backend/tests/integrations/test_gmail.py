"""Gmail read-only OAuth (own Google Cloud project): state + PKCE against a fake Google, incremental sync, revoke."""
from __future__ import annotations

import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from contracts import tables
from jhp.integrations.gmail import (
    GMAIL_SCOPE, REVOKE_UNCONFIRMED_MESSAGE, GmailError, GmailIntegration, ReconnectNeeded, _trusted_sender,
)
from jhp.integrations.safe_http import SafeFetcher
from jhp.integrations.store import IntegrationsStore, NetworkLog
from jhp.integrations.wiring import IntegrationServices

from .conftest import table_rows
from .fake_google import FakeGoogle, alert_mail

ALLOWED = "jobalerts-noreply@linkedin.com"


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def services(engine, clock, secrets_store, settings_repo):
    return IntegrationServices.create(engine, secrets_store, settings_repo, clock=clock)


@pytest.fixture
def gmail(services, google, secrets_store):
    secrets_store.put("gmail:client_id", google.client_id)
    secrets_store.put("gmail:client_secret", google.client_secret)
    IntegrationsStore(services.engine, services.clock).put(
        "gmail", {"name": "gmail", "enabled": True, "sender_allowlist": [ALLOWED]}, status="off")
    fetcher = SafeFetcher(resolver=lambda host: ["93.184.216.34"], transport=httpx.MockTransport(google.handler),
                          allowed_hosts=frozenset({"oauth2.googleapis.com", "gmail.googleapis.com"}), purpose="gmail",
                          netlog=NetworkLog(services.engine, services.clock))
    return GmailIntegration(services, fetcher)


def connect(gmail: GmailIntegration, google: FakeGoogle) -> dict:
    auth_url = gmail.start_authorization()
    fields = google.begin_auth(auth_url)
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    assert outcome.result == "ok" and outcome.task_id
    gmail.exchange(outcome.state_id)
    return fields


# ------------------------------------------------------------------------------------------------ authorization request

def test_authorization_url_has_state_pkce_s256_readonly_scope_and_loopback_redirect(gmail, google):
    url = gmail.start_authorization()
    parts = urlsplit(url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "accounts.google.com", "/o/oauth2/v2/auth")
    assert query["scope"] == GMAIL_SCOPE == "https://www.googleapis.com/auth/gmail.readonly"
    assert query["code_challenge_method"] == "S256" and len(query["code_challenge"]) == 43
    assert query["redirect_uri"] == "http://127.0.0.1:8765/api/oauth/gmail/callback"
    assert query["response_type"] == "code" and query["client_id"] == google.client_id
    assert len(query["state"]) >= 32 and query["access_type"] == "offline"
    assert "client_secret" not in url


def test_each_start_uses_fresh_state_and_challenge(gmail):
    a = {k: v[0] for k, v in parse_qs(urlsplit(gmail.start_authorization()).query).items()}
    b = {k: v[0] for k, v in parse_qs(urlsplit(gmail.start_authorization()).query).items()}
    assert a["state"] != b["state"] and a["code_challenge"] != b["code_challenge"]


def test_start_without_client_credentials_explains_what_is_missing(services, google):
    fetcher = SafeFetcher(resolver=lambda h: ["93.184.216.34"], transport=httpx.MockTransport(google.handler))
    with pytest.raises(GmailError, match="client"):
        GmailIntegration(services, fetcher).start_authorization()


def test_plain_state_is_never_stored(gmail, engine):
    fields = {k: v[0] for k, v in parse_qs(urlsplit(gmail.start_authorization()).query).items()}
    dump = json.dumps([r["config"] for r in table_rows(engine, tables.integrations)])
    assert fields["state"] not in dump and hashlib.sha256(fields["state"].encode()).hexdigest() in dump


# ------------------------------------------------------------------------------------------------ callback

def test_callback_rejects_unknown_reused_and_expired_state(gmail, google, clock, engine):
    fields = google.begin_auth(gmail.start_authorization())
    assert gmail.receive_callback(state="x" * 43, code="c", error=None).result == "invalid"
    first = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    assert first.result == "ok"
    assert gmail.receive_callback(state=fields["state"], code=fields["code"], error=None).result == "invalid"
    stale = google.begin_auth(gmail.start_authorization())
    clock.advance(minutes=11)
    assert gmail.receive_callback(state=stale["state"], code=stale["code"], error=None).result == "invalid"
    tasks = table_rows(engine, tables.tasks)
    assert len(tasks) == 1 and tasks[0]["kind"] == "gmail_exchange"
    assert fields["code"] not in tasks[0]["payload"] and fields["state"] not in tasks[0]["payload"]


def test_user_denied_consent_consumes_the_state_and_queues_nothing(gmail, google, engine):
    fields = google.begin_auth(gmail.start_authorization())
    assert gmail.receive_callback(state=fields["state"], code=None, error="access_denied").result == "denied"
    assert gmail.receive_callback(state=fields["state"], code=fields["code"], error=None).result == "invalid"
    assert table_rows(engine, tables.tasks) == []


def test_callback_without_code_is_invalid(gmail, google):
    fields = google.begin_auth(gmail.start_authorization())
    assert gmail.receive_callback(state=fields["state"], code=None, error=None).result == "invalid"


# ------------------------------------------------------------------------------------------------ exchange

def test_exchange_stores_the_refresh_token_only_in_the_secret_store(gmail, google, secrets_store, engine):
    fields = connect(gmail, google)
    assert secrets_store.get("gmail:refresh_token") == google.refresh_token
    stored = json.dumps([r["config"] for r in table_rows(engine, tables.integrations)])
    assert google.last_verifier and google.last_verifier not in stored and fields["code"] not in stored  # nothing pending
    assert secrets_store.statuses["gmail:refresh_token"][0] == "ok"
    everything = json.dumps({t.name: table_rows(engine, t) for t in (tables.integrations, tables.tasks, tables.event_log,
                                                                      tables.network_log)}, default=str)
    assert google.refresh_token not in everything and "access-fictional" not in everything
    info = IntegrationsStore(engine).get("gmail")
    assert info.status == "ok"
    assert [r for r in table_rows(engine, tables.network_log) if r["purpose"] == "gmail"]
    assert all(r["host"] in {"oauth2.googleapis.com", "gmail.googleapis.com"} for r in table_rows(engine, tables.network_log))


def test_pkce_mismatch_stores_nothing(gmail, google, secrets_store, engine):
    fields = google.begin_auth(gmail.start_authorization())
    google.challenge = "A" * 43  # Google bound the code to another verifier
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    with pytest.raises(GmailError):
        gmail.exchange(outcome.state_id)
    assert secrets_store.get("gmail:refresh_token") is None
    assert IntegrationsStore(engine).get("gmail").status == "error"
    assert IntegrationsStore(engine).get("gmail_oauth").config["pending"] == {}


def test_opt_in_oauth_grants_read_and_send_scope(gmail, google, secrets_store, engine):
    from jhp.integrations.gmail_oauth import GMAIL_SEND_SCOPE

    IntegrationsStore(engine).put("gmail", {"name": "gmail", "enabled": True, "send_followups": True})
    google.granted_scope = f"{GMAIL_SCOPE} {GMAIL_SEND_SCOPE}"
    fields = google.begin_auth(gmail.start_authorization())
    assert set(fields["scope"].split()) == {GMAIL_SCOPE, GMAIL_SEND_SCOPE}
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    gmail.exchange(outcome.state_id)
    assert secrets_store.get("gmail:followup_refresh_token") == google.refresh_token


def test_broader_scope_than_readonly_is_refused_and_revoked(gmail, google, secrets_store):
    google.granted_scope = f"{GMAIL_SCOPE} https://mail.google.com/"
    fields = google.begin_auth(gmail.start_authorization())
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    with pytest.raises(GmailError, match="scope"):
        gmail.exchange(outcome.state_id)
    assert secrets_store.get("gmail:refresh_token") is None and google.revoked == [google.refresh_token]


# ------------------------------------------------------------------------------------------------ sync

def test_google_alert_counters_and_authentication(gmail, google, services):
    from email.message import EmailMessage

    from jhp.integrations.email_alerts import GOOGLE_ALERTS

    unsupported = "other@example.org"
    IntegrationsStore(services.engine, services.clock).put(
        "gmail", {"name": "gmail", "enabled": True, "sender_allowlist": [GOOGLE_ALERTS, unsupported]}, status="off")
    connect(gmail, google)
    google.add_message("unsupported", alert_mail(unsupported))
    google.add_message("trusted", alert_mail(GOOGLE_ALERTS))
    google.add_message("spoof", alert_mail(GOOGLE_ALERTS))
    google.meta["spoof"] = {"auth": "mx.google.com; dmarc=fail header.from=google.com"}
    message = EmailMessage()
    message["From"] = GOOGLE_ALERTS
    message.set_content("https://example.org/story")
    google.add_message("unmatched", message.as_bytes())
    report = gmail.poll()
    assert (report.checked, report.sender_matches, report.unsupported, report.untrusted, report.unmatched) == (4, 4, 1, 1, 1)
    assert report.queued == 2 and "spoof" not in google.raw_fetches


def test_google_alert_accepts_only_known_job_targets_and_deduplicates():
    from jhp.integrations.email_alerts import GOOGLE_ALERTS, parse_alert_mail
    from jhp.integrations.eml import ParsedEmail

    html = ('<a href="https://www.google.com/url?url=https%3A%2F%2Fwww.linkedin.com%2Fjobs%2Fview%2F12345678">Engineer - Acme</a>'
            '<a href="https://www.linkedin.com/jobs/view/12345678/">Duplicate</a>'
            '<a href="https://www.google.com/url?url=http://127.0.0.1/jobs/view/23456789">Private</a>'
            '<a href="https://www.linkedin.com.example.org/jobs/view/12345679">Other</a>')
    mail = ParsedEmail(GOOGLE_ALERTS, "", "", html, "")
    assert [p.url for p in parse_alert_mail(mail, "gmail")] == ["https://www.linkedin.com/jobs/view/12345678/"]
    assert parse_alert_mail(ParsedEmail("other@google.com", "", "", html, ""), "gmail") == []


def test_only_allowlisted_senders_are_read(gmail, google):
    connect(gmail, google)
    google.add_message("m1", alert_mail(ALLOWED, marker="BODYMARK1"))
    google.add_message("m2", alert_mail("scammer@example.net", marker="BODYMARK2"))
    result = gmail.poll()
    assert google.raw_fetches == ["m1"]  # the other mail's body was never downloaded
    assert result.queued == 2 and result.messages_read == 1
    assert result.checked >= result.sender_matches == 1 and not result.unmatched


def test_bodies_and_subjects_are_not_stored(gmail, google, engine):
    connect(gmail, google)
    google.add_message("m1", alert_mail(ALLOWED, subject="SUBJECT-CANARY", marker="BODY-CANARY"))
    gmail.poll()
    dump = json.dumps({t.name: table_rows(engine, t) for t in tables.metadata.sorted_tables}, default=str)
    assert "BODY-CANARY" not in dump and "SUBJECT-CANARY" not in dump
    inbox = table_rows(engine, tables.inbox)
    assert len(inbox) == 2 and inbox[0]["origin"] == "gmail"


def test_history_id_makes_the_next_poll_incremental(gmail, google, engine):
    connect(gmail, google)
    google.add_message("m1", alert_mail(ALLOWED))
    assert gmail.poll().messages_read == 1
    stored = IntegrationsStore(engine).get("gmail_state").config["history_id"]
    assert stored == str(google.history_id)
    google.raw_fetches.clear()
    assert gmail.poll().messages_read == 0 and google.raw_fetches == []
    google.add_message("m3", alert_mail(ALLOWED, sample="indeed_alert.html"))  # sender is linkedin, template picks nothing
    result = gmail.poll()
    assert google.raw_fetches == ["m3"] and result.messages_read == 1
    assert ("gmail.googleapis.com", "/gmail/v1/users/me/history") in google.requests


def test_expired_history_falls_back_to_a_bounded_full_sync(gmail, google):
    connect(gmail, google)
    google.add_message("m1", alert_mail(ALLOWED))
    gmail.poll()
    google.history_404 = True
    google.raw_fetches.clear()
    assert gmail.poll().messages_read == 1  # re-listed, idempotent inbox keeps it from duplicating


def test_invalid_grant_asks_for_reconnect(gmail, google, engine, secrets_store):
    connect(gmail, google)
    google.invalid_grant = True
    with pytest.raises(ReconnectNeeded):
        gmail.poll()
    row = IntegrationsStore(engine).get("gmail")
    assert row.status == "needs_reconnect" and google.refresh_token not in (row.last_error or "")


def test_poll_without_connection_does_nothing(gmail):
    assert gmail.poll().queued == 0


# ------------------------------------------------------------------------------------------------ revoke

def test_revoke_calls_google_deletes_the_token_and_state(gmail, google, secrets_store, engine):
    connect(gmail, google)
    google.add_message("m1", alert_mail(ALLOWED))
    gmail.poll()
    gmail.revoke()
    assert google.revoked == [google.refresh_token]
    assert secrets_store.get("gmail:refresh_token") is None
    assert IntegrationsStore(engine).get("gmail").status == "off"
    assert IntegrationsStore(engine).get("gmail_state") is None


def test_revoke_still_deletes_locally_when_google_is_unreachable(gmail, google, secrets_store):
    connect(gmail, google)
    google.revoke_status = 500
    gmail.revoke()
    assert secrets_store.get("gmail:refresh_token") is None


def test_pkce_verifier_is_random_rfc7636_shaped_and_independent_of_state_and_client_secret(gmail, google, secrets_store):
    verifiers = []
    for _ in range(3):
        url = gmail.start_authorization()
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        entries = json.loads(secrets_store.get("gmail:oauth_pending"))
        entry = next(e for k, e in entries.items() if k == hashlib.sha256(query["state"].encode()).hexdigest())
        verifiers.append(entry["verifier"])
        assert len(entry["verifier"]) == 43 and set(entry["verifier"]) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        import base64

        assert query["code_challenge"] == base64.urlsafe_b64encode(hashlib.sha256(entry["verifier"].encode()).digest()).decode().rstrip("=")
        assert entry["verifier"] not in (query["state"], google.client_secret) and google.client_secret not in entry["verifier"]
    assert len(set(verifiers)) == 3


def test_the_verifier_and_code_live_only_in_the_secret_store_and_vanish_after_use(gmail, google, secrets_store, engine):
    fields = google.begin_auth(gmail.start_authorization())
    pending_secret = secrets_store.get("gmail:oauth_pending")
    verifier = next(iter(json.loads(pending_secret).values()))["verifier"]
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    assert fields["code"] in secrets_store.get("gmail:oauth_pending")
    row = json.dumps(IntegrationsStore(engine).get("gmail_oauth").config)
    assert verifier not in row and fields["code"] not in row and fields["state"] not in row
    gmail.exchange(outcome.state_id)
    assert secrets_store.get("gmail:oauth_pending") is None, "the pending secret is deleted when its last entry is used"
    assert google.last_verifier == verifier


def test_expired_authorisations_are_pruned_without_a_new_start(gmail, google, secrets_store, engine, clock):
    gmail.start_authorization()
    assert secrets_store.get("gmail:oauth_pending")
    clock.advance(minutes=11)
    gmail.prune_expired()
    assert secrets_store.get("gmail:oauth_pending") is None
    assert IntegrationsStore(engine).get("gmail_oauth").config["pending"] == {}


def test_a_denied_or_invalid_callback_removes_the_secret_entry(gmail, google, secrets_store):
    fields = google.begin_auth(gmail.start_authorization())
    assert gmail.receive_callback(state=fields["state"], code=None, error="access_denied").result == "denied"
    assert secrets_store.get("gmail:oauth_pending") is None


def test_concurrent_callbacks_with_one_state_queue_exactly_one_exchange(gmail, google, engine):
    import threading

    fields = google.begin_auth(gmail.start_authorization())
    barrier = threading.Barrier(6)
    outcomes = []

    def hit():
        barrier.wait()
        outcomes.append(gmail.receive_callback(state=fields["state"], code=fields["code"], error=None).result)

    threads = [threading.Thread(target=hit) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["invalid"] * 5 + ["ok"]
    assert [t["kind"] for t in table_rows(engine, tables.tasks)] == ["gmail_exchange"]


def test_a_concurrent_start_cannot_wipe_a_just_stored_code(gmail, google, engine):
    import threading

    fields = google.begin_auth(gmail.start_authorization())
    barrier = threading.Barrier(5)

    def starter():
        barrier.wait()
        gmail.start_authorization()

    threads = [threading.Thread(target=starter) for _ in range(4)]
    for t in threads:
        t.start()
    barrier.wait()
    assert gmail.receive_callback(state=fields["state"], code=fields["code"], error=None).result == "ok"
    for t in threads:
        t.join()
    pending = IntegrationsStore(engine).get("gmail_oauth").config["pending"]
    assert len(pending) <= 5 and any(entry.get("code") for entry in pending.values()), "the claimed code survived the starts"


def test_spam_and_trash_are_never_ingested_even_from_an_allow_listed_sender(gmail, google):
    connect(gmail, google)
    google.add_message("spam1", alert_mail(ALLOWED))
    google.add_message("trash1", alert_mail(ALLOWED))
    google.add_message("fine1", alert_mail(ALLOWED))
    google.meta["spam1"] = {"labels": ["SPAM"]}
    google.meta["trash1"] = {"labels": ["INBOX", "TRASH"]}
    result = gmail.poll()
    assert google.raw_fetches == ["fine1"], "filtered messages are not even downloaded"
    assert result.untrusted == 2 and result.messages_read == 1


def test_dmarc_must_pass_in_the_receiving_servers_result(gmail, google):
    connect(gmail, google)
    cases = {
        "passes": "mx.google.com; spf=pass; dmarc=pass (p=NONE) header.from=linkedin.com",
        "fails": "mx.google.com; spf=fail; dmarc=fail (p=REJECT) header.from=linkedin.com",
        "none": "mx.google.com; dmarc=none header.from=linkedin.com",
        "unparsable": "garbage without any verdict",
        "absent": None,
        "forgedsecond": ["mx.google.com; dmarc=fail header.from=linkedin.com", "evil.example.net; dmarc=pass"],
    }
    for name, auth in cases.items():
        google.add_message(name, alert_mail(ALLOWED))
        google.meta[name] = {"auth": auth}
    result = gmail.poll()
    assert google.raw_fetches == ["passes"], "only the topmost dmarc=pass is trusted; a sender-supplied pass further down is not"
    assert result.untrusted == 5


def test_a_spoofed_display_name_or_other_sender_is_still_ignored_before_any_trust_check(gmail, google):
    connect(gmail, google)
    google.add_message("other", alert_mail("scammer@example.net"))
    result = gmail.poll()
    assert google.raw_fetches == [] and result.untrusted == 0 and result.messages_read == 0


# ------------------------------------------------------------------------------------------------ Authentication-Results parsing


def _trusted(auth_values, address="jobalerts-noreply@linkedin.com", labels=("INBOX",)):
    headers = [{"name": "Authentication-Results", "value": v} for v in auth_values]
    return _trusted_sender({"labelIds": list(labels)}, headers, address)


@pytest.mark.parametrize("auth", [
    # the three bypasses found in review
    "mx.google.com; dkim=pass header.i=@linkedin.com; spf=pass (google.com: domain of dmarc=pass@attacker.example designates 1.2.3.4 as permitted sender) smtp.mailfrom=x@attacker.example; dmarc=fail (p=REJECT) header.from=linkedin.com",
    "relay.attacker.example; dmarc=pass header.from=linkedin.com",
    "mx.google.com; dkim=none (dmarc=pass); dmarc=fail header.from=linkedin.com",
    # more variants
    "mx.google.com; spf=pass smtp.mailfrom=\"dmarc=pass@x\"; dmarc=fail header.from=linkedin.com",
    "mx.google.com.attacker.example; dmarc=pass header.from=linkedin.com",
    "evil; mx.google.com; dmarc=pass header.from=linkedin.com",
    "mx.google.com; dmarc=pass header.from=attacker.example",
    "mx.google.com; dmarc=pass",
    "mx.google.com; dmarc=none header.from=linkedin.com",
    "mx.google.com; dmarc=pass header.from=linkedin.com; dmarc=fail header.from=linkedin.com",
    "", "garbage", ";;;", "mx.google.com", "dmarc=pass header.from=linkedin.com",
])
def test_dmarc_bypass_attempts_are_untrusted(auth):
    assert _trusted([auth]) is False


@pytest.mark.parametrize("auth", [
    "mx.google.com; dkim=pass header.i=@linkedin.com header.s=s1; spf=pass (google.com: domain of bounce@linkedin.com designates 1.2.3.4 as permitted sender) smtp.mailfrom=bounce@linkedin.com; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=linkedin.com",
    "mx.google.com;\r\n       dkim=pass header.i=@linkedin.com;\r\n\tdmarc=pass (p=NONE\r\n sp=NONE dis=NONE)\r\n header.from=linkedin.com",
    "MX.GOOGLE.COM; DMARC=PASS HEADER.FROM=LinkedIn.com",
    "mx.google.com; dmarc=pass (comment (nested) here) header.from=linkedin.com; spf=pass",
])
def test_genuine_google_results_are_trusted(auth):
    assert _trusted([auth]) is True


def test_the_topmost_google_result_decides_and_conflicts_are_untrusted():
    good = "mx.google.com; dmarc=pass header.from=linkedin.com"
    bad = "mx.google.com; dmarc=fail header.from=linkedin.com"
    assert _trusted([good]) is True
    assert _trusted([bad, good]) is False and _trusted([good, bad]) is False
    assert _trusted(["relay.example; dmarc=pass header.from=linkedin.com", good]) is False, "the topmost one must be Google's own"
    assert _trusted([good, "relay.example; dmarc=fail"]) is True, "a foreign server's later header does not veto Google's"
    assert _trusted([]) is False


def test_spam_label_and_a_different_from_domain_are_untrusted():
    good = "mx.google.com; dmarc=pass header.from=linkedin.com"
    assert _trusted([good], labels=("SPAM",)) is False
    assert _trusted([good], address="jobs@e.linkedin.com") is False, "header.from must equal the From domain"


# ------------------------------------------------------------------------------------------------ revoke leaves nothing behind

def _assert_nothing_left(engine, secrets_store):
    assert "gmail:refresh_token" not in secrets_store.values and "gmail:oauth_pending" not in secrets_store.values
    store = IntegrationsStore(engine)
    assert store.get("gmail_state") is None and store.get("gmail_oauth") is None
    assert store.get("gmail").status == "off"


def test_revoke_also_removes_a_half_finished_sign_in(gmail, google, secrets_store, engine):
    connect(gmail, google)
    fields = google.begin_auth(gmail.start_authorization())  # a second sign-in, back from Google but not exchanged yet
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    assert "gmail:oauth_pending" in secrets_store.values  # verifier and one-time code
    gmail.revoke()
    _assert_nothing_left(engine, secrets_store)
    with pytest.raises(GmailError, match="expired"):
        gmail.exchange(outcome.state_id)  # the queued exchange task finds nothing: revoked stays revoked
    assert "gmail:refresh_token" not in secrets_store.values


@pytest.mark.parametrize("failure", [400, 429, 500, 503, httpx.ConnectError("down"), RuntimeError("unexpected")])
def test_revoke_removes_everything_local_whatever_google_answers(gmail, google, secrets_store, engine, failure):
    connect(gmail, google)
    gmail.start_authorization()
    original = google.handler

    def handler(request):
        if request.url.path == "/revoke":
            if isinstance(failure, Exception):
                raise failure
            return httpx.Response(failure, json={"error": "x"})
        return original(request)

    gmail._fetcher._transport = httpx.MockTransport(handler)
    if isinstance(failure, RuntimeError):
        with pytest.raises(RuntimeError):
            gmail.revoke()
    else:
        gmail.revoke()
    _assert_nothing_left(engine, secrets_store)
    error = IntegrationsStore(engine).get("gmail").last_error
    if failure == 400:  # Google no longer knows the token: it is revoked
        assert error is None
    else:
        assert error == REVOKE_UNCONFIRMED_MESSAGE


def test_revoke_twice_and_without_a_connection_is_harmless(gmail, google, secrets_store, engine):
    gmail.revoke()
    connect(gmail, google)
    gmail.revoke()
    gmail.revoke()
    assert google.revoked == [google.refresh_token]
    _assert_nothing_left(engine, secrets_store)


def test_the_verifier_and_the_code_are_masked_in_logs_on_their_own_not_only_as_part_of_the_stored_json(gmail, google):
    from jhp.core.redaction import redact

    fields = google.begin_auth(gmail.start_authorization())
    outcome = gmail.receive_callback(state=fields["state"], code=fields["code"], error=None)
    entry = gmail._secret_entries()[outcome.state_id]
    assert entry["code"] == fields["code"] and entry["verifier"] not in redact(f"trace {entry['verifier']} end")
    assert fields["code"] not in redact(f"trace {fields['code']} end")
