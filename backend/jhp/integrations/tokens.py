"""App-issued ingest tokens (contract A6).

A token is `jhp_it_` + 43 base64url characters (256 random bits). The plaintext is returned exactly once by
`issue`; the database keeps only its SHA-256. The `ingest_tokens` DDL has no `client` or `expires_at` column
yet (contract follow-up), so both live in the internal `integrations` row `ingest_token_meta`, written in the
same transaction as the token row. A token without metadata is unusable (fail closed).

`authenticate` compares digests with `hmac.compare_digest`, also on a miss (against a dummy digest), so a
caller cannot learn from timing whether a hash prefix exists.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, insert, select, update

from contracts import tables
from contracts.api_models import IngestClient, IngestTokenCreated, IngestTokenInfo
from contracts.env import INGEST_TOKEN_BYTES, INGEST_TOKEN_PATTERN, INGEST_TOKEN_PREFIX
from contracts.ports import Clock
from jhp.db.engine import write_transaction
from jhp.integrations.store import SystemClock, iso, parse_iso

META_ROW = "ingest_token_meta"
MAX_ACTIVE_TOKENS = 20
CONTRIB_DEFAULT_LIFETIME = timedelta(days=90)  # contrib tokens sit in shell environments: they expire unless told otherwise
_PATTERN = re.compile(INGEST_TOKEN_PATTERN)
_DUMMY_DIGEST = hashlib.sha256(b"jhp-dummy-token").hexdigest()


class TokenLimitError(ValueError):
    """Too many active tokens; revoke one first."""


@dataclass(frozen=True)
class AuthenticatedToken:
    id: int
    client: IngestClient
    label: str


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class IngestTokenStore:
    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()

    # ----------------------------------------------------------------- metadata row (client, expires_at)
    def _read_meta(self, conn) -> dict[str, dict[str, str | None]]:
        row = conn.execute(select(tables.integrations.c.config).where(tables.integrations.c.name == META_ROW)).first()
        return json.loads(row[0]) if row else {}

    def _write_meta(self, conn, meta: dict[str, dict[str, str | None]]) -> None:
        text = json.dumps(meta, sort_keys=True)
        exists = conn.execute(select(tables.integrations.c.name).where(tables.integrations.c.name == META_ROW)).first()
        if exists:
            conn.execute(update(tables.integrations).where(tables.integrations.c.name == META_ROW).values(config=text))
        else:
            conn.execute(insert(tables.integrations).values(name=META_ROW, config=text, status="internal"))

    # ----------------------------------------------------------------- operations
    def issue(self, label: str, client: IngestClient, expires_at: datetime | None) -> IngestTokenCreated:
        now = self._clock.now()
        if expires_at is None and client == "contrib":
            expires_at = now + CONTRIB_DEFAULT_LIFETIME
        if expires_at is not None:
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)  # a naive time is read as UTC, never a 500
            if expires_at <= now:
                raise ValueError("expires_at must be in the future")
        token = INGEST_TOKEN_PREFIX + base64.urlsafe_b64encode(secrets.token_bytes(INGEST_TOKEN_BYTES)).decode().rstrip("=")
        with write_transaction(self._engine) as conn:
            active = conn.execute(select(tables.ingest_tokens.c.id).where(tables.ingest_tokens.c.revoked_at.is_(None))).all()
            if len(active) >= MAX_ACTIVE_TOKENS:
                raise TokenLimitError(f"at most {MAX_ACTIVE_TOKENS} active tokens; revoke one first")
            result = conn.execute(insert(tables.ingest_tokens).values(
                token_sha256=_digest(token), label=label, scope="ingest", created_at=iso(now)))
            token_id = int(result.inserted_primary_key[0])
            meta = self._read_meta(conn)
            meta[str(token_id)] = {"client": client, "expires_at": iso(expires_at) if expires_at else None}
            self._write_meta(conn, meta)
        return IngestTokenCreated(id=token_id, label=label, client=client, created_at=now, expires_at=expires_at,
                                  last_used_at=None, revoked_at=None, token=token)

    def list(self) -> list[IngestTokenInfo]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(tables.ingest_tokens).order_by(tables.ingest_tokens.c.id)).all()
            meta = self._read_meta(conn)
        infos = []
        for row in rows:
            entry = meta.get(str(row.id))
            if entry is None:
                continue
            infos.append(IngestTokenInfo(
                id=row.id, label=row.label or "", client=entry["client"], created_at=parse_iso(row.created_at),
                expires_at=parse_iso(entry.get("expires_at")), last_used_at=parse_iso(row.last_used_at),
                revoked_at=parse_iso(row.revoked_at)))
        return infos

    def revoke(self, token_id: int) -> bool:
        with write_transaction(self._engine) as conn:
            result = conn.execute(
                update(tables.ingest_tokens)
                .where(tables.ingest_tokens.c.id == token_id, tables.ingest_tokens.c.revoked_at.is_(None))
                .values(revoked_at=iso(self._clock.now())))
            return result.rowcount == 1

    def authenticate(self, token: str | None) -> AuthenticatedToken | None:
        if not token or not _PATTERN.fullmatch(token):
            hmac.compare_digest(_DUMMY_DIGEST, _DUMMY_DIGEST)
            return None
        digest = _digest(token)
        now = self._clock.now()
        with write_transaction(self._engine) as conn:
            row = conn.execute(select(tables.ingest_tokens).where(tables.ingest_tokens.c.token_sha256 == digest)).first()
            stored = row.token_sha256 if row else _DUMMY_DIGEST
            if not hmac.compare_digest(stored, digest) or row is None or row.revoked_at is not None:
                return None
            entry = self._read_meta(conn).get(str(row.id))
            if entry is None or entry.get("client") not in ("extension", "contrib"):
                return None
            expires = parse_iso(entry.get("expires_at"))
            if expires is not None and now >= expires:
                return None
            conn.execute(update(tables.ingest_tokens).where(tables.ingest_tokens.c.id == row.id).values(last_used_at=iso(now)))
            return AuthenticatedToken(id=row.id, client=entry["client"], label=row.label or "")
