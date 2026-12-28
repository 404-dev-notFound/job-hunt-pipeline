"""Track scheduled recruiter follow-ups and delivery state per job."""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE job_followups(job_id TEXT PRIMARY KEY REFERENCES jobs(job_id) ON DELETE CASCADE,
      contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL, channel TEXT NOT NULL, status TEXT NOT NULL,
      due_at TEXT NOT NULL, updated_at TEXT NOT NULL, revision INTEGER NOT NULL, gmail_message_id TEXT,
      draft_body TEXT, error_code TEXT)""")
    op.execute("CREATE INDEX ix_job_followups_due ON job_followups(status, due_at)")


def downgrade() -> None:
    op.execute("DROP TABLE job_followups")
