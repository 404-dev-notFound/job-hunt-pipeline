"""POST /api/ingest/v1/*: token, Origin binding, tiers, size caps, rate limit, idempotency, fuzz."""
from __future__ import annotations

import copy
import json
import random
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import tables
from contracts.fixtures import FIXTURES_DIR
from contracts.models import MAX_INGEST_BODY_BYTES, SourceTiers, parse_inbox_payload
from jhp.api.routers import ingest as ingest_router
from jhp.integrations.tokens import IngestTokenStore
from jhp.integrations.wiring import IntegrationServices

from .conftest import FakeSettingsRepo, table_rows

EXT_ID = "abcdefghijklmnopabcdefghijklmnop"
EXT_ORIGIN = f"chrome-extension://{EXT_ID}"
POSTINGS = "/api/ingest/v1/postings"
EVENTS = "/api/ingest/v1/events"


def base_body(**overrides) -> dict:
    body = json.loads((FIXTURES_DIR / "ingest_posting.json").read_text(encoding="utf-8"))
    body["id"] = str(uuid.uuid4())
    body.update(overrides)
    return body


@pytest.fixture
def services(engine, clock, secrets_store):
    return IntegrationServices.create(
        engine, secrets_store, FakeSettingsRepo(SourceTiers(t2=True, t3=True, t4=True)), clock=clock, extension_id=EXT_ID)


@pytest.fixture
def client(services):
    app = FastAPI()
    app.include_router(ingest_router.router)
    app.state.integration_services = services
    return TestClient(app, base_url="http://127.0.0.1:8765")


@pytest.fixture
def ext_token(services):
    return IngestTokenStore(services.engine, services.clock).issue("ext", "extension", None).token


@pytest.fixture
def cli_token(services):
    return IngestTokenStore(services.engine, services.clock).issue("cli", "contrib", None).token


def ext_headers(token, **extra):
    return {"Authorization": f"Bearer {token}", "Origin": EXT_ORIGIN, "Content-Type": "application/json", **extra}


def cli_headers(token, **extra):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json", **extra}


_CLOCK: list = []


@pytest.fixture(autouse=True)
def _bind_clock(clock):
    _CLOCK[:] = [clock]


def post(client, headers, body=None, path=POSTINGS, raw: bytes | None = None, tick: bool = True):
    if tick:  # every call is 3 s after the previous one unless the test is about timing
        _CLOCK[0].advance(seconds=3)
    return client.post(path, headers=headers, content=raw if raw is not None else json.dumps(body if body is not None else base_body()))


# ------------------------------------------------------------------------------------------------ auth

def test_happy_path_extension_queues_posting_in_inbox(client, ext_token, engine):
    response = post(client, ext_headers(ext_token))
    assert response.status_code == 201 and response.json() == {"status": "queued", "job_id": None}
    row = table_rows(engine, tables.inbox)[0]
    posting = parse_inbox_payload(row["payload"])
    assert posting.origin == "extension" and posting.title == "AI Engineer" and row["origin"] == "extension"


def test_missing_wrong_or_malformed_token_is_401(client, ext_token):
    assert post(client, {"Origin": EXT_ORIGIN, "Content-Type": "application/json"}).status_code == 401
    assert post(client, ext_headers("jhp_it_" + "A" * 43)).status_code == 401
    assert post(client, {**ext_headers(ext_token), "Authorization": f"Basic {ext_token}"}).status_code == 401
    assert post(client, {**ext_headers(ext_token), "Authorization": "Bearer"}).status_code == 401
    assert post(client, ext_headers(ext_token[:-1])).status_code == 401
    assert post(client, {**ext_headers(ext_token), "Authorization": f"bearer  {ext_token}"}).status_code == 401


def test_401_body_does_not_say_why(client):
    response = post(client, ext_headers("jhp_it_" + "A" * 43))
    assert response.json() == {"errors": ["unauthorized"]}


def test_revoked_and_expired_tokens_are_401(client, services, clock):
    store = IngestTokenStore(services.engine, clock)
    revoked = store.issue("r", "extension", None)
    store.revoke(revoked.id)
    assert post(client, ext_headers(revoked.token)).status_code == 401
    expiring = store.issue("e", "extension", clock.now() + timedelta(minutes=5))
    assert post(client, ext_headers(expiring.token)).status_code == 201
    clock.advance(minutes=6)
    assert post(client, ext_headers(expiring.token)).status_code == 401


def test_foreign_origin_is_403_even_with_a_valid_token(client, ext_token, cli_token):
    for origin in ("https://evil.example.net", "http://127.0.0.1:8765", "null", EXT_ORIGIN + ".evil",
                   "chrome-extension://" + "z" * 32, "chrome-extension://"):
        assert post(client, ext_headers(ext_token, Origin=origin)).status_code == 403
        assert post(client, cli_headers(cli_token, Origin=origin)).status_code == 403


def test_extension_token_requires_the_extension_origin(client, ext_token):
    headers = ext_headers(ext_token)
    del headers["Origin"]
    assert post(client, headers).status_code == 403


def test_contrib_token_must_not_send_an_origin(client, cli_token):
    body = base_body(capture={**base_body()["capture"], "method": "guest_cli"})
    assert post(client, cli_headers(cli_token), body).status_code == 201
    assert post(client, cli_headers(cli_token, Origin=EXT_ORIGIN), base_body(capture={**body["capture"]})).status_code == 403


def test_no_extension_id_configured_means_extension_tokens_never_work(engine, clock, secrets_store):
    services = IntegrationServices.create(engine, secrets_store, FakeSettingsRepo(SourceTiers(t2=True)), clock=clock)
    app = FastAPI()
    app.include_router(ingest_router.router)
    app.state.integration_services = services
    token = IngestTokenStore(engine, clock).issue("e", "extension", None).token
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    assert post(client, ext_headers(token)).status_code == 403
    assert post(client, ext_headers(token, Origin="chrome-extension://")).status_code == 403


def test_bad_host_header_is_403(client, ext_token):
    assert post(client, ext_headers(ext_token, Host="evil.example.net")).status_code == 403
    assert post(client, ext_headers(ext_token, Host="127.0.0.1:8765")).status_code == 201


# ------------------------------------------------------------------------------------------------ binding and tiers

def test_methods_are_bound_to_the_token_client(client, ext_token, cli_token):
    cap = base_body()["capture"]
    assert post(client, ext_headers(ext_token), base_body(capture={**cap, "method": "guest_cli"})).status_code == 403
    assert post(client, cli_headers(cli_token), base_body(capture={**cap, "method": "extension_click"})).status_code == 403
    for method in ("paste", "email"):
        assert post(client, ext_headers(ext_token), base_body(capture={**cap, "method": method})).status_code == 403


def test_tiers_off_by_default_block_ingest(engine, clock, secrets_store):
    services = IntegrationServices.create(engine, secrets_store, FakeSettingsRepo(), clock=clock, extension_id=EXT_ID)
    app = FastAPI()
    app.include_router(ingest_router.router)
    app.state.integration_services = services
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    store = IngestTokenStore(engine, clock)
    ext, cli = store.issue("e", "extension", None).token, store.issue("c", "contrib", None).token
    assert post(client, ext_headers(ext)).status_code == 403
    cap = base_body()["capture"]
    assert post(client, cli_headers(cli), base_body(capture={**cap, "method": "guest_cli"})).status_code == 403
    assert post(client, cli_headers(cli), base_body(capture={**cap, "method": "helper_search"})).status_code == 403
    assert table_rows(engine, tables.inbox) == []


def test_source_must_match_the_page_host(client, ext_token):
    cap = base_body()["capture"]
    wrong = base_body(source="linkedin", capture={**cap, "page_url": "https://evil.example.net/jobs/view/1"})
    assert post(client, ext_headers(ext_token), wrong).status_code == 422
    ok = base_body(source="linkedin", capture={**cap, "page_url": "https://www.linkedin.com/jobs/view/1/"})
    assert post(client, ext_headers(ext_token), ok).status_code == 201
    lookalike = base_body(source="indeed", capture={**cap, "page_url": "https://indeed.com.evil.example/viewjob"})
    assert post(client, ext_headers(ext_token), lookalike).status_code == 422


# ------------------------------------------------------------------------------------------------ validation

def test_html_unknown_fields_and_bad_urls_are_422_without_echo(client, ext_token):
    secret = "ZZ-ECHO-CANARY"
    for body in (
        base_body(description_text=f"<script>{secret}</script>"),
        base_body(title=f"<b>{secret}</b>"),
        {**base_body(), "cookies": secret},
        base_body(apply_url="http://jobs.example.com/x"),
        base_body(schema=2),
        base_body(id="not-a-uuid"),
    ):
        response = post(client, ext_headers(ext_token), body)
        assert response.status_code == 422, body
        assert secret not in response.text and set(response.json()) == {"errors"}


def test_html_field_rejected_even_when_split_by_entities_is_not_decoded_but_stored_as_text(client, ext_token, engine):
    body = base_body(description_text="Use C++ &lt; 3 years ​experience")
    assert post(client, ext_headers(ext_token), body).status_code == 201
    stored = parse_inbox_payload(table_rows(engine, tables.inbox)[0]["payload"])
    assert "​" not in stored.description_text


def test_spreadsheet_formula_prefixes_are_stripped_from_titles_and_companies(client, ext_token, engine):
    assert post(client, ext_headers(ext_token), base_body(title="=HYPERLINK(1)", company="@Acme", location="+1 Remote")).status_code == 201
    stored = parse_inbox_payload(table_rows(engine, tables.inbox)[0]["payload"])
    assert (stored.title, stored.company, stored.location) == ("HYPERLINK(1)", "Acme", "1 Remote")
    assert post(client, ext_headers(ext_token), base_body(title="=+-@")).status_code == 422


@pytest.mark.parametrize("field,value", [
    ("apply_url", "https://169.254.169.254/latest/meta-data/"), ("apply_url", "https://127.0.0.1:8765/api/integrations/gmail"),
    ("apply_url", "https://localhost/x"), ("apply_url", "https://intranet-host/x"), ("apply_url", "https://10.0.0.5/x"),
    ("apply_url", "https://jobs.example.com:8443/x"), ("company_url", "https://192.168.1.1/"), ("company_url", "https://[::1]/"),
])
def test_ingest_urls_get_the_same_hygiene_as_every_other_source(client, ext_token, engine, field, value):
    response = post(client, ext_headers(ext_token), base_body(**{field: value}))
    assert response.status_code == 422 and field in response.json()["errors"][0]
    assert table_rows(engine, tables.inbox) == []


def test_page_url_must_be_a_public_https_name_whatever_the_source(client, ext_token, engine):
    cap = base_body()["capture"]
    for url in ("https://192.168.1.1:8443/admin", "https://localhost/x", "https://intranet-host/x", "https://10.1.2.3/jobs/1"):
        response = post(client, ext_headers(ext_token), base_body(source="other", capture={**cap, "page_url": url}))
        assert response.status_code == 422, url
    assert table_rows(engine, tables.inbox) == []


def test_urls_are_stored_cleaned_and_text_fields_lose_formula_prefixes(client, ext_token, engine):
    cap = base_body()["capture"]
    body = base_body(capture={**cap, "page_url": "https://Boards.Example.com:443/jobs/view/1/#frag"},
                     apply_url="https://Jobs.Example.com/apply#x", salary_text="=HYPERLINK(1)", source_job_id="@SUM(1)")
    assert post(client, ext_headers(ext_token), body).status_code == 201
    stored = parse_inbox_payload(table_rows(engine, tables.inbox)[0]["payload"])
    assert stored.url == "https://boards.example.com/jobs/view/1/" and stored.apply_url == "https://jobs.example.com/apply"
    assert stored.salary.text == "HYPERLINK(1)" and stored.listing_identity.posting_id == "SUM(1)"


def test_wall_event_urls_must_be_public_https_names(client, ext_token):
    event = {"type": "wall", "source": "other", "wall": "login", "url": "https://10.0.0.5/login", "at": "2026-12-09T10:00:00Z", "evidence": "x"}
    assert post(client, ext_headers(ext_token), event, path=EVENTS).status_code == 422


def test_content_type_must_be_json(client, ext_token):
    response = post(client, {**ext_headers(ext_token), "Content-Type": "text/plain"})
    assert response.status_code == 415


def test_body_over_512kb_is_413_by_content_length_and_when_streamed(client, ext_token):
    huge = b"{" + b" " * (MAX_INGEST_BODY_BYTES + 10) + b"}"
    assert post(client, ext_headers(ext_token), raw=huge).status_code == 413

    def chunks():
        for _ in range(100):
            yield b" " * 10000

    _CLOCK[0].advance(seconds=3)
    response = client.post(POSTINGS, headers=ext_headers(ext_token), content=chunks())
    assert response.status_code == 413


def test_oversize_description_is_422(client, ext_token):
    assert post(client, ext_headers(ext_token), base_body(description_text="x" * 60001)).status_code == 422


# ------------------------------------------------------------------------------------------------ idempotency, rate limit

def test_idempotent_on_client_id(client, ext_token, engine, clock):
    body = base_body()
    assert post(client, ext_headers(ext_token), body).json()["status"] == "queued"
    clock.advance(seconds=3)
    assert post(client, ext_headers(ext_token), body).json()["status"] == "duplicate"
    assert len(table_rows(engine, tables.inbox)) == 1
    assert table_rows(engine, tables.inbox)[0]["client_id"] == body["id"]


def test_min_spacing_of_two_seconds_is_429_with_retry_after(client, ext_token, clock):
    assert post(client, ext_headers(ext_token), tick=False).status_code == 201
    response = post(client, ext_headers(ext_token), tick=False)
    assert response.status_code == 429 and response.json()["retry_after"] >= 1
    clock.advance(seconds=2)
    assert post(client, ext_headers(ext_token), tick=False).status_code == 201


def test_thirty_requests_per_minute_per_token(client, ext_token, cli_token, clock):
    for _ in range(30):
        assert post(client, ext_headers(ext_token), tick=False).status_code == 201
        clock.advance(seconds=2)
    # 30 accepted in 60 s: the 31st inside the window is refused, a different token is unaffected
    clock.advance(seconds=-1)
    limited = post(client, ext_headers(ext_token), tick=False)
    assert limited.status_code == 429 and limited.json()["retry_after"] >= 1
    cap = base_body()["capture"]
    assert post(client, cli_headers(cli_token), base_body(capture={**cap, "method": "guest_cli"}), tick=False).status_code == 201
    clock.advance(seconds=61)
    assert post(client, ext_headers(ext_token), tick=False).status_code == 201


def test_unauthenticated_flood_is_throttled(client, clock):
    codes = [post(client, ext_headers("jhp_it_" + "A" * 43), tick=False).status_code for _ in range(200)]
    assert codes[0] == 401 and 429 in codes


# ------------------------------------------------------------------------------------------------ contrib walls

def test_paused_source_blocks_contrib_postings_after_three_walls(client, cli_token, clock):
    event = {"type": "wall", "source": "linkedin", "wall": "rate_limited", "url": "https://www.linkedin.com/jobs/search?x=1",
             "at": "2026-12-09T10:00:00Z", "evidence": "HTTP 429"}
    for _ in range(3):
        assert post(client, cli_headers(cli_token), event, path=EVENTS).status_code == 202
        clock.advance(seconds=3)
    cap = base_body()["capture"]
    li = base_body(source="linkedin", capture={**cap, "method": "guest_cli", "page_url": "https://www.linkedin.com/jobs/view/5/"})
    response = post(client, cli_headers(cli_token), li)
    assert response.status_code == 403 and "paused" in response.json()["errors"][0]
    other = base_body(source="other", capture={**cap, "method": "guest_cli"})
    assert post(client, cli_headers(cli_token), other).status_code == 201


def test_events_endpoint_validates_and_records(client, ext_token, engine):
    event = {"type": "wall", "source": "indeed", "wall": "captcha", "url": "https://ae.indeed.com/viewjob?jk=1",
             "at": "2026-12-09T10:00:00Z", "evidence": "title: Just a moment"}
    response = post(client, ext_headers(ext_token), event, path=EVENTS)
    assert response.status_code == 202 and response.content == b""
    assert table_rows(engine, tables.source_events)[0]["wall"] == "captcha"
    assert post(client, ext_headers(ext_token), {**event, "wall": "other"}, path=EVENTS).status_code == 422
    assert post(client, ext_headers(ext_token), {**event, "extra": 1}, path=EVENTS).status_code == 422
    assert post(client, {"Origin": EXT_ORIGIN}, event, path=EVENTS).status_code == 401


# ------------------------------------------------------------------------------------------------ CORS

def test_cors_headers_only_for_the_extension_origin(client, ext_token):
    ok = post(client, ext_headers(ext_token))
    assert ok.headers["access-control-allow-origin"] == EXT_ORIGIN and "origin" in ok.headers["vary"].lower()
    denied = post(client, ext_headers(ext_token, Origin="https://evil.example.net"))
    assert denied.status_code == 403 and "access-control-allow-origin" not in denied.headers


def test_preflight_for_the_extension_origin_only(client):
    ok = client.options(POSTINGS, headers={"Origin": EXT_ORIGIN, "Access-Control-Request-Method": "POST",
                                           "Access-Control-Request-Headers": "authorization,content-type"})
    assert ok.status_code == 204 and ok.headers["access-control-allow-origin"] == EXT_ORIGIN
    assert "authorization" in ok.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in ok.headers
    bad = client.options(POSTINGS, headers={"Origin": "https://evil.example.net", "Access-Control-Request-Method": "POST"})
    assert bad.status_code == 403 and "access-control-allow-origin" not in bad.headers


# ------------------------------------------------------------------------------------------------ fuzz

def _mutate(rng: random.Random, value):
    if isinstance(value, dict):
        out = copy.deepcopy(value)
        key = rng.choice(list(out))
        action = rng.choice(["drop", "mutate", "extra"])
        if action == "drop":
            del out[key]
        elif action == "extra":
            out[f"x{rng.randint(0, 99)}"] = _junk(rng)
        else:
            out[key] = _mutate(rng, out[key]) if isinstance(out[key], dict) else _junk(rng)
        return out
    return _junk(rng)


def _junk(rng: random.Random):
    return rng.choice([None, 0, -1, 10**30, 1.5, "", "x" * 70000, "<b>", "\x00", "\ud800", [], {}, [1] * 100, True,
                       "https://", "🔥" * 500, {"a": {"b": {}}}])


def test_fuzzed_bodies_never_cause_a_5xx_or_a_stored_row_that_violates_the_contract(client, ext_token, engine, clock):
    rng = random.Random(1234)
    for _ in range(250):
        clock.advance(seconds=3)
        mode = rng.choice(["mutate", "bytes", "truncate", "types"])
        if mode == "mutate":
            raw = json.dumps(_mutate(rng, base_body()), ensure_ascii=False).encode("utf-8", errors="replace")
        elif mode == "bytes":
            raw = bytes(rng.randrange(256) for _ in range(rng.randint(0, 600)))
        elif mode == "truncate":
            full = json.dumps(base_body()).encode()
            raw = full[: rng.randint(0, len(full))]
        else:
            raw = json.dumps(rng.choice([[], "x", 1, None, [base_body()], {"a": [1, 2, {"b": None}]}])).encode()
        response = post(client, ext_headers(ext_token), raw=raw)
        assert response.status_code in (201, 413, 422, 429), (mode, response.status_code, raw[:80])
    for row in table_rows(engine, tables.inbox):
        parse_inbox_payload(row["payload"])


def test_deeply_nested_json_is_422_not_500(client, ext_token):
    raw = b"[" * 100000 + b"]" * 100000
    assert post(client, ext_headers(ext_token), raw=raw).status_code == 422


# ------------------------------------------------------------------------------------------------ body reading cap (unit)

class _FakeRequest:
    def __init__(self, headers, chunks):
        self.headers = headers
        self.pulled = 0
        self._chunks = chunks

    async def stream(self):
        for chunk in self._chunks():
            self.pulled += 1
            yield chunk


def test_streamed_body_without_content_length_stops_at_the_cap_instead_of_being_read_to_the_end():
    import asyncio

    request = _FakeRequest({}, lambda: (b"x" * 10000 for _ in range(100000)))
    assert asyncio.run(ingest_router._read_body(request)) is None
    assert request.pulled * 10000 <= MAX_INGEST_BODY_BYTES + 10000, "memory stays bounded by the cap"


def test_declared_content_length_over_the_cap_is_refused_without_reading_anything():
    import asyncio

    request = _FakeRequest({"content-length": str(MAX_INGEST_BODY_BYTES + 1)}, lambda: iter([b"x"]))
    assert asyncio.run(ingest_router._read_body(request)) is None and request.pulled == 0
    bad = _FakeRequest({"content-length": "abc"}, lambda: iter([b"x"]))
    assert asyncio.run(ingest_router._read_body(bad)) is None and bad.pulled == 0


def test_a_body_exactly_at_the_cap_is_read():
    import asyncio

    request = _FakeRequest({"content-length": str(MAX_INGEST_BODY_BYTES)}, lambda: iter([b"x" * MAX_INGEST_BODY_BYTES]))
    assert len(asyncio.run(ingest_router._read_body(request))) == MAX_INGEST_BODY_BYTES


def test_token_endpoint_accepts_a_naive_expiry_and_refuses_a_past_one_without_a_500(client):
    ok = client.post("/api/ingest-tokens", json={"label": "x", "client": "extension", "expires_at": "2026-12-30T10:00:00"})
    assert ok.status_code == 201 and ok.json()["expires_at"].startswith("2026-12-30T10:00:00")
    past = client.post("/api/ingest-tokens", json={"label": "x", "client": "extension", "expires_at": "2020-01-01T00:00:00"})
    assert past.status_code == 422
    contrib = client.post("/api/ingest-tokens", json={"label": "cli", "client": "contrib"})
    assert contrib.status_code == 201 and contrib.json()["expires_at"] is not None


def _wall_event(source="linkedin"):
    return {"type": "wall", "source": source, "wall": "login", "url": f"https://www.{source}.com/login", "at": "2026-12-09T10:00:00Z", "evidence": "x"}


def test_wall_events_are_only_accepted_from_tiers_that_are_switched_on(engine, clock, secrets_store):
    services = IntegrationServices.create(engine, secrets_store, FakeSettingsRepo(SourceTiers(t2=True)), clock=clock, extension_id=EXT_ID)
    app = FastAPI()
    app.include_router(ingest_router.router)
    app.state.integration_services = services
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    store = IngestTokenStore(engine, clock)
    ext, cli = store.issue("e", "extension", None).token, store.issue("c", "contrib", None).token
    assert post(client, ext_headers(ext), _wall_event(), path=EVENTS).status_code == 202
    assert post(client, cli_headers(cli), _wall_event(), path=EVENTS).status_code == 403, "T3 and T4 are off"
    assert len(table_rows(engine, tables.source_events)) == 1


def test_extension_walls_do_not_pause_the_contrib_tools(client, ext_token, cli_token):
    for _ in range(4):
        assert post(client, ext_headers(ext_token), _wall_event(), path=EVENTS).status_code == 202
    cap = base_body()["capture"]
    li = base_body(source="linkedin", capture={**cap, "method": "guest_cli", "page_url": "https://www.linkedin.com/jobs/view/5/"})
    assert post(client, cli_headers(cli_token), li).status_code == 201
    for _ in range(3):
        assert post(client, cli_headers(cli_token), _wall_event(), path=EVENTS).status_code == 202
    li2 = base_body(source="linkedin", capture={**cap, "method": "guest_cli", "page_url": "https://www.linkedin.com/jobs/view/6/"})
    assert post(client, cli_headers(cli_token), li2).status_code == 403


@pytest.mark.parametrize("host", ["0x7f.0.0.1", "0177.0.0.1", "127.0.0.01", "127.1", "2130706433"])
def test_ingest_refuses_numeric_spellings_of_loopback(client, ext_token, engine, host):
    cap = base_body()["capture"]
    assert post(client, ext_headers(ext_token), base_body(source="other", capture={**cap, "page_url": f"https://{host}/x"})).status_code == 422
    assert post(client, ext_headers(ext_token), base_body(apply_url=f"https://{host}/x")).status_code == 422
    assert table_rows(engine, tables.inbox) == []
