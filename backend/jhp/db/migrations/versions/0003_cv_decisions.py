"""cv_decisions: the user's accept/dismiss marks on suggested CV changes (contract follow-up).

Revision ID: 0003
Revises: 0002
"""
from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

CREATE_CV_DECISIONS = """CREATE TABLE cv_decisions(job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE, slot_id TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('accepted','dismissed')), decided_at TEXT NOT NULL, PRIMARY KEY(job_id, slot_id))"""


def upgrade() -> None:
    op.execute(CREATE_CV_DECISIONS)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS cv_decisions")
