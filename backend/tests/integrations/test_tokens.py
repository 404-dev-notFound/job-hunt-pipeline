"""Ingest tokens: 256-bit, prefixed, stored only as SHA-256, constant-time lookup, expiry and revocation."""
from __future__ import annotations

import hashlib
import re
from datetime import timedelta

import pytest
from sqlalchemy import update

from contracts import tables
from contracts.env import INGEST_TOKEN_PATTERN
from jhp.integrations.tokens import MAX_ACTIVE_TOKENS, IngestTokenStore, TokenLimitError

from .conftest import table_rows


@pytest.fixture
def store(engine, clock):
    return IngestTokenStore(engine, clock)


def test_issue_returns_the_token_once_and_stores_only_the_hash(store, engine):
    created = store.issue("My Chrome", "extension", None)
    assert re.fullmatch(INGEST_TOKEN_PATTERN, created.token)
    rows = table_rows(engine, tables.ingest_tokens)
    assert len(rows) == 1 and rows[0]["token_sha256"] == hashlib.sha256(created.token.encode()).hexdigest()
    assert created.token not in str(rows) and created.token[7:] not in str(table_rows(engine, tables.integrations))
    assert created.client == "extension" and created.label == "My Chrome" and created.revoked_at is None
    info = store.list()[0]
    assert not hasattr(info, "token") and info.id == created.id


def test_tokens_are_unique_and_random(store):
    assert len({store.issue(f"t{i}", "contrib", None).token for i in range(20)}) == 20


def test_authenticate_accepts_valid_token_and_records_use(store, clock):
    created = store.issue("c", "contrib", None)
    clock.advance(seconds=5)
    auth = store.authenticate(created.token)
    assert auth and auth.id == created.id and auth.client == "contrib"
    assert store.list()[0].last_used_at == clock.now()


@pytest.mark.parametrize("bad", [
    "", "jhp_it_", "x" * 50, "jhp_it_" + "A" * 42, "jhp_it_" + "A" * 44, "jhp_it_" + "!" * 43, "Bearer abc", None,
    "jhp_it_" + "A" * 43,
])
def test_authenticate_rejects_wrong_tokens(store, bad):
    store.issue("c", "contrib", None)
    assert store.authenticate(bad) is None


def test_authenticate_rejects_revoked_and_expired(store, clock):
    revoked = store.issue("r", "extension", None)
    assert store.revoke(revoked.id) is True
    assert store.authenticate(revoked.token) is None
    assert store.revoke(revoked.id) is False and store.revoke(9999) is False

    expiring = store.issue("e", "extension", clock.now() + timedelta(hours=1))
    assert store.authenticate(expiring.token) is not None
    clock.advance(hours=1, seconds=1)
    assert store.authenticate(expiring.token) is None


def test_expiry_in_the_past_is_refused(store, clock):
    with pytest.raises(ValueError):
        store.issue("e", "extension", clock.now() - timedelta(seconds=1))


def test_client_and_expiry_are_columns_of_the_token_row(store, engine, clock):
    store.issue("browser", "extension", None)
    store.issue("cli", "contrib", clock.now() + timedelta(days=2))
    assert [(r["client"], r["expires_at"]) for r in table_rows(engine, tables.ingest_tokens)] == [
        ("extension", None), ("contrib", "2026-12-11T10:00:00Z")]
    assert table_rows(engine, tables.integrations) == [], "the stopgap ingest_token_meta row is gone"
    assert [(i.client, i.expires_at) for i in store.list()] == [("extension", None), ("contrib", clock.now() + timedelta(days=2))]


def test_a_token_without_a_client_fails_closed_and_takes_no_place(store, engine):
    created = store.issue("c", "extension", None)
    with engine.begin() as conn:
        conn.execute(update(tables.ingest_tokens).values(client=None))
    assert store.authenticate(created.token) is None and store.list() == []
    for i in range(MAX_ACTIVE_TOKENS):  # it cannot be listed or revoked, so it must not use up the cap either
        store.issue(f"t{i}", "contrib", None)


def test_a_stopgap_metadata_row_is_no_longer_believed(store, engine):
    """Whoever can write `integrations` must not be able to give a token another client or a longer life."""
    from jhp.integrations.store import IntegrationsStore

    created = store.issue("c", "contrib", None)
    IntegrationsStore(engine).put("ingest_token_meta", {str(created.id): {"client": "extension", "expires_at": None}})
    assert store.authenticate(created.token).client == "contrib"


def test_rotation_is_revoke_then_issue(store):
    old = store.issue("c", "extension", None)
    store.revoke(old.id)
    new = store.issue("c", "extension", None)
    assert store.authenticate(old.token) is None and store.authenticate(new.token)


def test_active_token_cap(store):
    for i in range(MAX_ACTIVE_TOKENS):
        store.issue(f"t{i}", "contrib", None)
    with pytest.raises(TokenLimitError):
        store.issue("one too many", "contrib", None)
    store.revoke(store.list()[0].id)
    store.issue("fits again", "contrib", None)


def test_contrib_tokens_expire_after_90_days_unless_told_otherwise_and_extension_tokens_do_not(store, clock):
    contrib = store.issue("c", "contrib", None)
    assert contrib.expires_at == clock.now() + timedelta(days=90)
    assert store.issue("e", "extension", None).expires_at is None
    explicit = store.issue("c2", "contrib", clock.now() + timedelta(days=1))
    assert explicit.expires_at == clock.now() + timedelta(days=1)
    clock.advance(days=91)
    assert store.authenticate(contrib.token) is None


def test_a_naive_expiry_is_read_as_utc(store, clock):
    naive = (clock.now() + timedelta(hours=2)).replace(tzinfo=None)
    created = store.issue("n", "extension", naive)
    assert created.expires_at.utcoffset() == timedelta(0)
    with pytest.raises(ValueError):
        store.issue("old", "extension", (clock.now() - timedelta(hours=1)).replace(tzinfo=None))
