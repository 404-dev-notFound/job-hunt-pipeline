"""scan_source_results: what each source returned in each scan (the Activity page).

Revision ID: 0007
Revises: 0006
"""
from __future__ import annotations

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

CREATE_SCAN_SOURCE_RESULTS = """CREATE TABLE scan_source_results(id INTEGER PRIMARY KEY, scan_cycle_id INTEGER NOT NULL, run_id INTEGER, source_id INTEGER NOT NULL,
  source_name TEXT NOT NULL, provider TEXT, status TEXT NOT NULL, postings_found INTEGER NOT NULL DEFAULT 0,
  postings_recent INTEGER NOT NULL DEFAULT 0, postings_new INTEGER NOT NULL DEFAULT 0, pages_read INTEGER NOT NULL DEFAULT 0,
  truncated INTEGER NOT NULL DEFAULT 0, truncation_reason TEXT, error_code TEXT,
  http_status INTEGER, duration_ms INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL, UNIQUE(scan_cycle_id, source_id))"""


def upgrade() -> None:
    op.execute(CREATE_SCAN_SOURCE_RESULTS)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS scan_source_results")
