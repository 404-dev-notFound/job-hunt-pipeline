"""Envelope encryption of secrets at rest (contract A1).

AES-256-GCM, key = HKDF-SHA256(master.key, info=jhp/secrets/v1), 12-byte random nonce per write,
AAD = `secrets|<name>|v<key_version>` so a ciphertext copied to another row (or version) fails to
decrypt. The master key is loaded from the init-created file and is refused when it is not a
regular file of 32 bytes or (POSIX) is readable by group or others.

A key-check value (the encrypted constant KEYCHECK_PLAINTEXT) lives in the database so a lost
jhp_secrets volume with a surviving jhp_data volume is detected at start (see jhp.db.keycheck).
"""
from __future__ import annotations

import base64
import os
import secrets as _secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from contracts.env import MASTER_KEY_BYTES, SECRETS_HKDF_INFO, SECRETS_NONCE_BYTES, secrets_aad

KEYCHECK_NAME = "_keycheck"
KEYCHECK_PLAINTEXT = b"jhp-key-check-v1"
ACCESS_INFO = b"jhp/access-token/v1"


class CryptoError(Exception):
    """Base class; messages never contain key material or plaintext."""


class MasterKeyError(CryptoError):
    """master.key is missing, malformed or too permissive."""


class DecryptError(CryptoError):
    """The ciphertext failed authentication: wrong key, tampered bytes, or a different row/AAD."""


@dataclass(frozen=True)
class Sealed:
    ciphertext: bytes
    nonce: bytes
    key_version: int


def load_master_key(path: Path) -> bytes:
    """Read master.key; refuse symlinks, non-regular files, wrong size, group/world access (POSIX)."""
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise MasterKeyError("master.key is missing: run the init service first") from exc
    if not stat.S_ISREG(info.st_mode):
        raise MasterKeyError("master.key is not a regular file")
    if info.st_size != MASTER_KEY_BYTES:
        raise MasterKeyError("master.key has an unexpected size")
    if os.name == "posix" and info.st_mode & 0o077:
        raise MasterKeyError("master.key is readable by group or others")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        data = b""
        while len(data) < MASTER_KEY_BYTES + 1:
            chunk = os.read(fd, MASTER_KEY_BYTES + 1 - len(data))
            if not chunk:
                break
            data += chunk
    finally:
        os.close(fd)
    if len(data) != MASTER_KEY_BYTES:
        raise MasterKeyError("master.key has an unexpected size")
    return data


def derive_key(master_key: bytes, info: bytes = SECRETS_HKDF_INFO) -> bytes:
    if len(master_key) != MASTER_KEY_BYTES:
        raise MasterKeyError("master key must be 32 bytes")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(master_key)


def encrypt(master_key: bytes, name: str, plaintext: bytes, key_version: int = 1) -> Sealed:
    nonce = _secrets.token_bytes(SECRETS_NONCE_BYTES)
    aad = secrets_aad(name, key_version) if name != KEYCHECK_NAME else _keycheck_aad(key_version)
    ciphertext = AESGCM(derive_key(master_key)).encrypt(nonce, plaintext, aad)
    return Sealed(ciphertext, nonce, key_version)


def decrypt(master_key: bytes, name: str, sealed: Sealed) -> bytes:
    aad = secrets_aad(name, sealed.key_version) if name != KEYCHECK_NAME else _keycheck_aad(sealed.key_version)
    try:
        return AESGCM(derive_key(master_key)).decrypt(sealed.nonce, sealed.ciphertext, aad)
    except InvalidTag as exc:
        raise DecryptError("secret failed authentication") from exc
    except ValueError as exc:  # wrong nonce length
        raise DecryptError("secret is malformed") from exc


def _keycheck_aad(key_version: int) -> bytes:
    return f"keycheck|v{key_version}".encode("ascii")


def access_token(master_key: bytes) -> str:
    """The app access token: deterministic from master.key so no storage is needed; scanner never holds the key."""
    raw = derive_key(master_key, ACCESS_INFO)
    return "jhp_at_" + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
