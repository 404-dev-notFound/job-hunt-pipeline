import pytest

from jhp.db.engine import create_db_engine
from jhp.db.migrate import upgrade_database


@pytest.fixture
def engine(tmp_path):
    """A migrated database (alembic head) in tmp_path; generated at test time, never committed."""
    eng = create_db_engine(tmp_path / "app.sqlite")
    upgrade_database(eng, tmp_path / "backups")
    yield eng
    eng.dispose()
