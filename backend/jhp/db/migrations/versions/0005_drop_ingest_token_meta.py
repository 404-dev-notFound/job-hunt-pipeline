"""Move the last ingest-token metadata into `ingest_tokens` and drop the stopgap `ingest_token_meta` row.

0002 added `client` and `expires_at` and filled them once, but the code kept writing both to the stopgap row, so
tokens issued since then have them only there. This copies them for every token that has no client yet and deletes the
row; from now on the table is the only place. A token without usable metadata keeps client NULL, which makes it
unusable (fail closed); that includes one whose expiry cannot be read, because NULL there would mean "never expires".

Revision ID: 0005
Revises: 0004
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

CLIENTS = ("extension", "contrib")


def _metadata(text: str | None) -> dict[str, tuple[str, str | None]]:
    """{token id: (client, expires_at)} of the well-formed entries."""
    try:
        raw = json.loads(text or "{}")
    except ValueError:
        return {}
    usable = {}
    for token_id, entry in raw.items() if isinstance(raw, dict) else ():
        if not isinstance(entry, dict) or entry.get("client") not in CLIENTS:
            continue
        expires_at = entry.get("expires_at")
        if expires_at is None or _is_timestamp(expires_at):
            usable[token_id] = (entry["client"], expires_at)
    return usable


def _is_timestamp(value: object) -> bool:
    try:
        return isinstance(value, str) and datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except ValueError:
        return False


def upgrade() -> None:
    connection = op.get_bind()
    row = connection.exec_driver_sql("SELECT config FROM integrations WHERE name='ingest_token_meta'").first()
    if row is None:
        return
    for token_id, (client, expires_at) in _metadata(row[0]).items():
        connection.exec_driver_sql("UPDATE ingest_tokens SET client=?, expires_at=? WHERE id=? AND client IS NULL", (client, expires_at, token_id))
    op.execute("DELETE FROM integrations WHERE name='ingest_token_meta'")


def downgrade() -> None:
    connection = op.get_bind()
    rows = connection.exec_driver_sql("SELECT id, client, expires_at FROM ingest_tokens WHERE client IS NOT NULL").all()
    if rows:
        meta = {str(r[0]): {"client": r[1], "expires_at": r[2]} for r in rows}
        connection.exec_driver_sql("INSERT OR REPLACE INTO integrations(name, config, status) VALUES ('ingest_token_meta', ?, 'internal')",
                                   (json.dumps(meta, sort_keys=True),))
