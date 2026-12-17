import os
import sqlite3
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

SCHEMA_SQL = BACKEND_DIR / "contracts" / "schema.sql"

# Tests assert the generic defaults, so they must not depend on the caller's environment.
for _var in ("JHP_CONTACT_EMAIL", "JHP_BASE_CV"):
    os.environ.pop(_var, None)


@pytest.fixture
def sqlite_db(tmp_path):
    """A fresh SQLite file with contracts/schema.sql applied (the shared A2 DDL).

    Yields an open sqlite3 connection with foreign keys on. The file lives in
    tmp_path and is generated at test time: the repo never stores .sqlite files.
    """
    connection = sqlite3.connect(tmp_path / "app.sqlite")
    connection.executescript(SCHEMA_SQL.read_text(encoding="utf-8"))
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        yield connection
    finally:
        connection.close()
