"""Import a legacy tracker.db (backend/store.py) into the local-first database.

Usage: python scripts/import_tracker.py LEGACY_DB [--data-dir DIR]

Run it inside the app image or a checkout with the backend requirements installed; with the compose
stack stopped (the api and worker hold the database open otherwise). The legacy file is opened read-only.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("legacy_db", type=Path)
    parser.add_argument("--data-dir", type=Path, default=None, help="JHP_DATA_DIR (default: from the environment)")
    args = parser.parse_args(argv)
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from jhp.db.engine import create_db_engine, database_path
    from jhp.db.migrate import upgrade_database
    from jhp.db.tracker_import import import_legacy_tracker

    if not args.legacy_db.is_file():
        sys.stderr.write("import: legacy database not found\n")
        return 1
    path = database_path(args.data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(path)
    try:
        upgrade_database(engine, path.parent / "backups")
        report = import_legacy_tracker(engine, args.legacy_db)
    finally:
        engine.dispose()
    sys.stdout.write(f"imported {report.imported}, skipped {report.skipped_existing} existing and "
                     f"{report.skipped_invalid} invalid, {report.contacts} contacts\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
