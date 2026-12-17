import os
import secrets

import pytest

from jhp.core import crypto

MASTER = bytes(range(32))


def test_round_trip():
    sealed = crypto.encrypt(MASTER, "ai:anthropic", b"sk-ant-secret-value")
    assert b"secret-value" not in sealed.ciphertext
    assert crypto.decrypt(MASTER, "ai:anthropic", sealed) == b"sk-ant-secret-value"


def test_aad_binds_row():
    sealed = crypto.encrypt(MASTER, "ai:anthropic", b"value")
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt(MASTER, "ai:gemini", sealed)
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt(MASTER, "ai:anthropic", crypto.Sealed(sealed.ciphertext, sealed.nonce, 2))


def test_tamper_detected():
    sealed = crypto.encrypt(MASTER, "apollo", b"value")
    flipped = bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:]
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt(MASTER, "apollo", crypto.Sealed(flipped, sealed.nonce, 1))
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt(MASTER, "apollo", crypto.Sealed(sealed.ciphertext, b"short", 1))


def test_wrong_master_key_fails():
    sealed = crypto.encrypt(MASTER, "apollo", b"value")
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt(secrets.token_bytes(32), "apollo", sealed)


def test_nonce_unique_and_12_bytes():
    nonces = {crypto.encrypt(MASTER, "apollo", b"v").nonce for _ in range(200)}
    assert len(nonces) == 200
    assert all(len(n) == 12 for n in nonces)


def test_unknown_secret_name_refused():
    with pytest.raises(ValueError):
        crypto.encrypt(MASTER, "not-a-secret", b"v")


def test_keycheck_uses_its_own_aad():
    sealed = crypto.encrypt(MASTER, crypto.KEYCHECK_NAME, crypto.KEYCHECK_PLAINTEXT)
    assert crypto.decrypt(MASTER, crypto.KEYCHECK_NAME, sealed) == crypto.KEYCHECK_PLAINTEXT


def test_access_token_is_stable_and_key_bound():
    token = crypto.access_token(MASTER)
    assert token == crypto.access_token(MASTER)
    assert token.startswith("jhp_at_") and len(token) == len("jhp_at_") + 43
    assert token != crypto.access_token(secrets.token_bytes(32))


def test_load_master_key_ok(tmp_path):
    path = tmp_path / "master.key"
    path.write_bytes(MASTER)
    path.chmod(0o400)
    assert crypto.load_master_key(path) == MASTER


def test_load_master_key_missing(tmp_path):
    with pytest.raises(crypto.MasterKeyError, match="missing"):
        crypto.load_master_key(tmp_path / "master.key")


def test_load_master_key_wrong_size(tmp_path):
    path = tmp_path / "master.key"
    path.write_bytes(b"short")
    with pytest.raises(crypto.MasterKeyError, match="size"):
        crypto.load_master_key(path)


def test_load_master_key_not_regular(tmp_path):
    (tmp_path / "master.key").mkdir()
    with pytest.raises(crypto.MasterKeyError, match="regular"):
        crypto.load_master_key(tmp_path / "master.key")


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
@pytest.mark.parametrize("mode", [0o440, 0o404, 0o644])
def test_refuses_world_readable_key(tmp_path, mode):
    path = tmp_path / "master.key"
    path.write_bytes(MASTER)
    path.chmod(mode)
    with pytest.raises(crypto.MasterKeyError, match="group or others"):
        crypto.load_master_key(path)


@pytest.mark.skipif(os.name != "posix", reason="symlinks and modes")
def test_refuses_symlinked_key(tmp_path):
    real = tmp_path / "real.key"
    real.write_bytes(MASTER)
    real.chmod(0o400)
    link = tmp_path / "master.key"
    link.symlink_to(real)
    with pytest.raises(crypto.MasterKeyError, match="regular"):
        crypto.load_master_key(link)
