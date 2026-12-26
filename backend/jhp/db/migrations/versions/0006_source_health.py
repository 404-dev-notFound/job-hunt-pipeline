"""sources.status_reason and sources.next_retry_at: why a source brings nothing, and when a failing one is tried again.

Two plain ADD COLUMNs: existing rows get NULL (no reason known, no wait).

Revision ID: 0006
Revises: 0005
"""
from __future__ import annotations

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sources ADD COLUMN status_reason TEXT")
    op.execute("ALTER TABLE sources ADD COLUMN next_retry_at TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE sources DROP COLUMN next_retry_at")
    op.execute("ALTER TABLE sources DROP COLUMN status_reason")
