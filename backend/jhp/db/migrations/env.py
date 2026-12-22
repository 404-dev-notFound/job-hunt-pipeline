"""Alembic environment: migrations always run on the connection the caller provides (jhp.db.migrate)."""
from __future__ import annotations

from alembic import context

config = context.config
connection = config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through jhp.db.migrate.upgrade_database")

context.configure(connection=connection, target_metadata=None, render_as_batch=True)
with context.begin_transaction():
    context.run_migrations()
