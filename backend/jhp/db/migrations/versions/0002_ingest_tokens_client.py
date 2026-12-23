"""ingest_tokens gets `client`, `expires_at` and CHECK(scope='ingest') (contract follow-up).

SQLite cannot add a CHECK to an existing column, so the table is rebuilt: the old one is renamed, the new one is
created with exactly the DDL of contracts/schema.sql (so the migrated text equals the contract), rows are copied
and the old table is dropped. `client` and `expires_at` are backfilled from the stopgap `ingest_token_meta`
integrations row that WP9 wrote before these columns existed; a token with no metadata keeps client NULL.

Revision ID: 0002
Revises: 0001
"""
from __future__ import annotations

import json

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

CREATE_INGEST_TOKENS = """CREATE TABLE ingest_tokens(id INTEGER PRIMARY KEY, token_sha256 TEXT UNIQUE NOT NULL, label TEXT,
  scope TEXT NOT NULL DEFAULT 'ingest' CHECK(scope='ingest'), created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT,
  client TEXT CHECK(client IS NULL OR client IN ('extension','contrib')), expires_at TEXT)"""
CLIENTS = ("extension", "contrib")


def _stopgap_meta(connection) -> dict[str, dict]:
    row = connection.exec_driver_sql("SELECT config FROM integrations WHERE name='ingest_token_meta'").first()
    if row is None:
        return {}
    try:
        meta = json.loads(row[0])
    except ValueError:
        return {}
    return meta if isinstance(meta, dict) else {}


def _clean(entry: object) -> tuple[str | None, str | None]:
    if not isinstance(entry, dict):
        return None, None
    client = entry.get("client")
    expires_at = entry.get("expires_at")
    return (client if client in CLIENTS else None), (expires_at if isinstance(expires_at, str) else None)


def upgrade() -> None:
    connection = op.get_bind()
    meta = _stopgap_meta(connection)
    op.execute("ALTER TABLE ingest_tokens RENAME TO ingest_tokens_old")
    op.execute(CREATE_INGEST_TOKENS)
    for row in connection.exec_driver_sql(
            "SELECT id, token_sha256, label, created_at, last_used_at, revoked_at FROM ingest_tokens_old").all():
        client, expires_at = _clean(meta.get(str(row[0])))
        connection.exec_driver_sql(
            "INSERT INTO ingest_tokens(id, token_sha256, label, scope, created_at, last_used_at, revoked_at, client, expires_at)"
            " VALUES (?, ?, ?, 'ingest', ?, ?, ?, ?, ?)", (*row, client, expires_at))
    op.execute("DROP TABLE ingest_tokens_old")


def downgrade() -> None:
    op.execute("ALTER TABLE ingest_tokens RENAME TO ingest_tokens_new")
    op.execute("""CREATE TABLE ingest_tokens(id INTEGER PRIMARY KEY, token_sha256 TEXT UNIQUE NOT NULL, label TEXT, scope TEXT DEFAULT 'ingest',
  created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT)""")
    op.execute("INSERT INTO ingest_tokens(id, token_sha256, label, scope, created_at, last_used_at, revoked_at)"
               " SELECT id, token_sha256, label, scope, created_at, last_used_at, revoked_at FROM ingest_tokens_new")
    op.execute("DROP TABLE ingest_tokens_new")
