"""SecretStore over the `secrets` table (contracts.ports.SecretStore).

Values are encrypted with AES-256-GCM (jhp.core.crypto) and exist in plaintext only inside
`put` (before sealing) and `get` (after opening); nothing is cached, logged or returned by list_info.
The key-check row (name `_keycheck`) proves the master key still matches the data.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Connection, Engine, delete, insert, select, update

from contracts import tables
from contracts.models import SECRET_NAMES, USER_SECRET_NAMES, SecretInfo
from jhp.core import crypto
from jhp.core.redaction import register_secret
from jhp.db._time import to_text, utc_now
from jhp.db.engine import read_connection, write_transaction

LAST4_MIN_LENGTH = 12  # never reveal the tail of a short value


class KeyMismatchError(RuntimeError):
    """The database holds encrypted data that this master.key cannot open."""


def _last4(plaintext: str) -> str | None:
    return plaintext[-4:] if len(plaintext) >= LAST4_MIN_LENGTH else None


class DbSecretStore:
    def __init__(self, engine: Engine, master_key: bytes) -> None:
        self._engine = engine
        self._master_key = master_key

    # ---- ports.SecretStore
    def put(self, name: str, plaintext: str) -> None:
        self._require_name(name)
        if not plaintext:
            raise ValueError("secret value must not be empty")
        key = plaintext.partition("\n")[2] if name == "ai:openai_compatible" else plaintext
        register_secret(key, pinned=True)
        with write_transaction(self._engine) as conn:
            sealed = crypto.encrypt(self._master_key, name, plaintext.encode("utf-8"), self._version_for_write(conn))
            values = {
                "ciphertext": sealed.ciphertext, "nonce": sealed.nonce, "key_version": sealed.key_version,
                "last4": _last4(key), "status": "untested", "last_tested_at": None, "last_error_code": None,
            }
            exists = conn.execute(select(tables.secrets.c.name).where(tables.secrets.c.name == name)).first()
            if exists:
                conn.execute(update(tables.secrets).where(tables.secrets.c.name == name).values(**values))
            else:
                conn.execute(insert(tables.secrets).values(name=name, created_at=to_text(utc_now()), **values))

    def get(self, name: str) -> str | None:
        self._require_name(name)
        row = self._row(name)
        if row is None:
            return None
        sealed = crypto.Sealed(bytes(row.ciphertext), bytes(row.nonce), row.key_version)
        plaintext = crypto.decrypt(self._master_key, name, sealed).decode("utf-8")
        key = plaintext.partition("\n")[2] if name == "ai:openai_compatible" else plaintext
        register_secret(key, pinned=True)
        return plaintext

    def delete(self, name: str) -> None:
        self._require_name(name)
        with write_transaction(self._engine) as conn:
            conn.execute(delete(tables.secrets).where(tables.secrets.c.name == name))

    def set_status(self, name: str, status: str, tested_at: datetime, error_code: str | None = None) -> None:
        self._require_name(name)
        with write_transaction(self._engine) as conn:
            conn.execute(update(tables.secrets).where(tables.secrets.c.name == name).values(
                status=status, last_tested_at=to_text(tested_at), last_error_code=error_code))

    def list_info(self) -> list[SecretInfo]:
        with read_connection(self._engine) as conn:
            rows = conn.execute(select(tables.secrets.c.name, tables.secrets.c.last4, tables.secrets.c.status)
                                .where(tables.secrets.c.name.in_(USER_SECRET_NAMES)).order_by(tables.secrets.c.name)).all()
        return [SecretInfo(name=r.name, last4=r.last4, status=r.status) for r in rows]

    # ---- key check and rotation
    def ensure_keycheck(self) -> None:
        """Create the key-check row on first start; raise KeyMismatchError when the key does not match the data."""
        row = self._row(crypto.KEYCHECK_NAME)
        if row is None:
            self._reject_orphaned_secrets()
            self._write_keycheck()
            return
        sealed = crypto.Sealed(bytes(row.ciphertext), bytes(row.nonce), row.key_version)
        try:
            if crypto.decrypt(self._master_key, crypto.KEYCHECK_NAME, sealed) != crypto.KEYCHECK_PLAINTEXT:
                raise crypto.DecryptError("key check value differs")
        except crypto.DecryptError as exc:
            raise KeyMismatchError(
                "master.key does not match the stored data (was the jhp_secrets volume lost or replaced?). "
                "Restore the original jhp_secrets volume, or start fresh with `docker compose down -v`."
            ) from exc

    def has_keycheck(self) -> bool:
        return self._row(crypto.KEYCHECK_NAME) is not None

    def keycheck_matches(self) -> bool:
        """True when the stored key-check value opens with this store's key (read-only; False when absent or wrong)."""
        row = self._row(crypto.KEYCHECK_NAME)
        if row is None:
            return False
        sealed = crypto.Sealed(bytes(row.ciphertext), bytes(row.nonce), row.key_version)
        try:
            return crypto.decrypt(self._master_key, crypto.KEYCHECK_NAME, sealed) == crypto.KEYCHECK_PLAINTEXT
        except crypto.DecryptError:
            return False

    def rotate_master_key(self, new_master_key: bytes) -> int:
        """Re-wrap every secret (and the key-check value) under `new_master_key`; returns the new key_version."""
        with write_transaction(self._engine) as conn:
            rows = conn.execute(select(tables.secrets)).all()
            version = max([r.key_version for r in rows], default=1) + 1
            for row in rows:
                sealed = crypto.Sealed(bytes(row.ciphertext), bytes(row.nonce), row.key_version)
                plaintext = crypto.decrypt(self._master_key, row.name, sealed)
                fresh = crypto.encrypt(new_master_key, row.name, plaintext, version)
                conn.execute(update(tables.secrets).where(tables.secrets.c.name == row.name).values(
                    ciphertext=fresh.ciphertext, nonce=fresh.nonce, key_version=version))
            if not any(r.name == crypto.KEYCHECK_NAME for r in rows):
                fresh = crypto.encrypt(new_master_key, crypto.KEYCHECK_NAME, crypto.KEYCHECK_PLAINTEXT, version)
                conn.execute(insert(tables.secrets).values(
                    name=crypto.KEYCHECK_NAME, ciphertext=fresh.ciphertext, nonce=fresh.nonce,
                    key_version=version, status="untested", created_at=to_text(utc_now())))
        self._master_key = new_master_key
        return version

    def access_generation(self) -> int:
        row = self._row(crypto.ACCESS_GEN_NAME)
        if row is None:
            return 1
        sealed = crypto.Sealed(bytes(row.ciphertext), bytes(row.nonce), row.key_version)
        return int(crypto.decrypt(self._master_key, crypto.ACCESS_GEN_NAME, sealed).decode("ascii"))

    def access_token(self) -> str:
        """The token a login needs right now, derived from the key this store really uses (not one read earlier)."""
        return crypto.access_token(self._master_key, self.access_generation())

    def set_access_generation(self, generation: int) -> None:
        with write_transaction(self._engine) as conn:
            sealed = crypto.encrypt(self._master_key, crypto.ACCESS_GEN_NAME, str(generation).encode("ascii"),
                                    self._version_for_write(conn))
            conn.execute(delete(tables.secrets).where(tables.secrets.c.name == crypto.ACCESS_GEN_NAME))
            conn.execute(insert(tables.secrets).values(
                name=crypto.ACCESS_GEN_NAME, ciphertext=sealed.ciphertext, nonce=sealed.nonce,
                key_version=sealed.key_version, status="untested", created_at=to_text(utc_now())))

    def rotate_access_token(self) -> int:
        """Revoke every issued access token and cookie: the next token is derived from generation + 1."""
        generation = self.access_generation() + 1
        self.set_access_generation(generation)
        return generation

    def reset_keycheck(self) -> None:
        """Re-create the key-check row (used after delete-everything emptied the table)."""
        self._write_keycheck()

    # ---- internals
    @staticmethod
    def _require_name(name: str) -> None:
        if name not in SECRET_NAMES:
            raise ValueError(f"unknown secret name {name!r}")

    def _row(self, name: str):
        with read_connection(self._engine) as conn:
            return conn.execute(select(tables.secrets).where(tables.secrets.c.name == name)).first()

    def _version_for_write(self, conn: Connection) -> int:
        """The key_version to seal with, checked inside the write transaction: a process that kept the old key across a
        rotation must not store a value that nobody can open afterwards."""
        row = conn.execute(select(tables.secrets).where(tables.secrets.c.name == crypto.KEYCHECK_NAME)).first()
        if row is None:
            return 1
        try:
            crypto.decrypt(self._master_key, crypto.KEYCHECK_NAME,
                           crypto.Sealed(bytes(row.ciphertext), bytes(row.nonce), row.key_version))
        except crypto.DecryptError as exc:
            raise KeyMismatchError("master.key was rotated while this service was running: restart it") from exc
        return row.key_version

    def _write_keycheck(self) -> None:
        with write_transaction(self._engine) as conn:
            sealed = crypto.encrypt(self._master_key, crypto.KEYCHECK_NAME, crypto.KEYCHECK_PLAINTEXT, self._version_for_write(conn))
            conn.execute(delete(tables.secrets).where(tables.secrets.c.name == crypto.KEYCHECK_NAME))
            conn.execute(insert(tables.secrets).values(
                name=crypto.KEYCHECK_NAME, ciphertext=sealed.ciphertext, nonce=sealed.nonce,
                key_version=sealed.key_version, status="untested", created_at=to_text(utc_now())))

    def _reject_orphaned_secrets(self) -> None:
        """Secrets without a key-check row: try one; if it does not open, the key is wrong."""
        with read_connection(self._engine) as conn:
            row = conn.execute(select(tables.secrets).limit(1)).first()
        if row is None:
            return
        sealed = crypto.Sealed(bytes(row.ciphertext), bytes(row.nonce), row.key_version)
        try:
            crypto.decrypt(self._master_key, row.name, sealed)
        except crypto.DecryptError as exc:
            raise KeyMismatchError("master.key does not open the stored secrets") from exc
