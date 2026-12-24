"""job_scores.evaluation: the stored evaluate-step output behind GET /api/jobs/{id}/evaluation (contract follow-up).

A plain ADD COLUMN: existing rows get NULL, which the endpoint answers with 404.

Revision ID: 0004
Revises: 0003
"""
from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE job_scores ADD COLUMN evaluation TEXT CHECK(evaluation IS NULL OR json_valid(evaluation))")


def downgrade() -> None:
    op.execute("ALTER TABLE job_scores DROP COLUMN evaluation")
