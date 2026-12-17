import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from jhp.db import migrate
from jhp.db.engine import create_db_engine

BACKEND = str(Path(__file__).resolve().parents[2])
WRITER = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    from jhp.db.engine import create_db_engine
    from jhp.db.jobs_repo import SqlJobsRepo
    from jhp.db.logs import EventLog
    engine = create_db_engine(sys.argv[2])
    events, jobs = EventLog(engine), SqlJobsRepo(engine)
    for index in range(int(sys.argv[4])):
        events.append("stress", "proc", sys.argv[3], {"i": index})
        jobs.list_jobs(limit=5)
""")


@pytest.mark.slow
def test_wal_two_process_stress(tmp_path):
    path = tmp_path / "app.sqlite"
    engine = create_db_engine(path)
    migrate.upgrade_database(engine, tmp_path / "backups")
    count = 300
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, BACKEND, str(path), name, str(count)],
                              stderr=subprocess.PIPE, text=True) for name in ("api", "worker")]
    errors = [p.communicate(timeout=120)[1] for p in procs]
    assert [p.returncode for p in procs] == [0, 0], errors
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM event_log").scalar() == 2 * count
    migrate.integrity_check(engine)
    engine.dispose()
