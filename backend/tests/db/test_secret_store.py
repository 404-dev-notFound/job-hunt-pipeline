import secrets as pysecrets
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from jhp.core import crypto
from jhp.db.secret_store import DbSecretStore, KeyMismatchError

MASTER = pysecrets.token_bytes(32)
PLAIN = "sk-ant-api03-ABCDEFGHIJKLMNOP-wxyz"


@pytest.fixture
def store(engine):
    s = DbSecretStore(engine, MASTER)
    s.ensure_keycheck()
    return s


def _raw(engine, name):
    with engine.connect() as conn:
        return conn.exec_driver_sql("SELECT * FROM secrets WHERE name=?", (name,)).first()


def test_put_get_round_trip_and_ciphertext_hides_plaintext(store, engine):
    store.put("ai:anthropic", PLAIN)
    assert store.get("ai:anthropic") == PLAIN
    row = _raw(engine, "ai:anthropic")
    assert PLAIN.encode() not in bytes(row.ciphertext)
    assert row.last4 == "wxyz" and row.status == "untested"
    with engine.connect() as conn:
        dump = b"".join(bytes(v) if isinstance(v, bytes) else str(v).encode() for r in conn.exec_driver_sql("SELECT * FROM secrets") for v in r)
    assert PLAIN.encode() not in dump


def test_get_missing_is_none_and_delete_is_idempotent(store):
    assert store.get("apollo") is None
    store.delete("apollo")
    store.put("apollo", PLAIN)
    store.delete("apollo")
    assert store.get("apollo") is None


def test_unknown_name_and_empty_value_refused(store):
    with pytest.raises(ValueError):
        store.put("nope", "x")
    with pytest.raises(ValueError):
        store.get("nope")
    with pytest.raises(ValueError):
        store.put("apollo", "")


def test_short_values_do_not_reveal_last4(store):
    store.put("apollo", "short-one")
    assert store.list_info()[0].last4 is None


def test_overwrite_resets_status_and_uses_new_nonce(store, engine):
    store.put("apollo", PLAIN)
    first = bytes(_raw(engine, "apollo").nonce)
    store.set_status("apollo", "ok", datetime.now(UTC))
    assert store.list_info()[0].status == "ok"
    store.put("apollo", PLAIN + "x")
    assert bytes(_raw(engine, "apollo").nonce) != first
    assert store.list_info()[0].status == "untested"


def test_set_status_records_error_code(store, engine):
    store.put("ai:gemini", PLAIN)
    store.set_status("ai:gemini", "invalid_key", datetime(2026, 1, 1, tzinfo=UTC), "http_401")
    row = _raw(engine, "ai:gemini")
    assert (row.status, row.last_error_code) == ("invalid_key", "http_401")
    assert row.last_tested_at.startswith("2026-01-01")


def test_list_info_hides_keycheck_and_plaintext(store):
    store.put("ai:anthropic", PLAIN)
    infos = store.list_info()
    assert [i.name for i in infos] == ["ai:anthropic"]
    assert PLAIN not in repr(infos)


def test_ciphertext_swapped_between_rows_fails(store, engine):
    store.put("ai:anthropic", PLAIN)
    store.put("ai:gemini", "other-secret-value-1234")
    with engine.begin() as conn:
        src = conn.exec_driver_sql("SELECT ciphertext, nonce FROM secrets WHERE name='ai:anthropic'").first()
        conn.execute(text("UPDATE secrets SET ciphertext=:c, nonce=:n WHERE name='ai:gemini'"),
                     {"c": bytes(src.ciphertext), "n": bytes(src.nonce)})
    with pytest.raises(crypto.DecryptError):
        store.get("ai:gemini")


def test_tampered_row_detected(store, engine):
    store.put("apollo", PLAIN)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE secrets SET ciphertext = zeroblob(length(ciphertext)) WHERE name='apollo'")
    with pytest.raises(crypto.DecryptError):
        store.get("apollo")


def test_keycheck_created_once_and_matches(engine):
    s = DbSecretStore(engine, MASTER)
    s.ensure_keycheck()
    first = bytes(_raw(engine, crypto.KEYCHECK_NAME).ciphertext)
    s.ensure_keycheck()
    assert bytes(_raw(engine, crypto.KEYCHECK_NAME).ciphertext) == first


def test_key_check_mismatch_detected(engine):
    DbSecretStore(engine, MASTER).ensure_keycheck()
    with pytest.raises(KeyMismatchError, match="jhp_secrets"):
        DbSecretStore(engine, pysecrets.token_bytes(32)).ensure_keycheck()


def test_lost_keycheck_with_surviving_secrets_and_new_key_detected(engine):
    s = DbSecretStore(engine, MASTER)
    s.ensure_keycheck()
    s.put("apollo", PLAIN)
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM secrets WHERE name=?", (crypto.KEYCHECK_NAME,))
    with pytest.raises(KeyMismatchError):
        DbSecretStore(engine, pysecrets.token_bytes(32)).ensure_keycheck()
    DbSecretStore(engine, MASTER).ensure_keycheck()  # the right key heals it


def test_rotate_rewraps(store, engine):
    store.put("ai:anthropic", PLAIN)
    new_key = pysecrets.token_bytes(32)
    assert store.rotate_master_key(new_key) == 2
    assert _raw(engine, "ai:anthropic").key_version == 2
    assert store.get("ai:anthropic") == PLAIN
    fresh = DbSecretStore(engine, new_key)
    fresh.ensure_keycheck()
    assert fresh.get("ai:anthropic") == PLAIN
    with pytest.raises(KeyMismatchError):
        DbSecretStore(engine, MASTER).ensure_keycheck()
    with pytest.raises(crypto.DecryptError):
        DbSecretStore(engine, MASTER).get("ai:anthropic")


def test_reset_keycheck_after_wipe(store, engine):
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM secrets")
    store.reset_keycheck()
    store.ensure_keycheck()


def test_access_generation_rotates_and_is_rewrapped_with_the_master_key(store, engine):
    assert store.access_generation() == 1
    assert store.rotate_access_token() == 2 and store.access_generation() == 2
    assert store.list_info() == []  # internal rows are never listed
    new_key = pysecrets.token_bytes(32)
    store.rotate_master_key(new_key)
    assert DbSecretStore(engine, new_key).access_generation() == 2
    assert crypto.access_token(MASTER, 1) != crypto.access_token(MASTER, 2)


def test_stored_plaintext_is_registered_for_redaction_and_wipe_clears_it(store):
    from jhp.core.redaction import redact
    value = "prefixless-apollo-key-77aa88bb"
    store.put("apollo", value)
    assert value not in redact(f"provider rejected {value}")
    from jhp.core.redaction import forget_all_secrets
    forget_all_secrets()
    store.get("apollo")  # reading re-registers it
    assert value not in redact(f"provider rejected {value}")


def test_internal_oauth_pending_secret_is_stored_encrypted_but_never_listed(store, engine):
    store.put("gmail:oauth_pending", "pkce-verifier-for-test-only")
    assert store.get("gmail:oauth_pending") == "pkce-verifier-for-test-only"
    assert b"pkce-verifier" not in bytes(_raw(engine, "gmail:oauth_pending").ciphertext)
    store.put("apollo", PLAIN)
    assert [info.name for info in store.list_info()] == ["apollo"]
    store.delete("gmail:oauth_pending")
    assert store.get("gmail:oauth_pending") is None
