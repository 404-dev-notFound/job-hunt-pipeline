"""SQLite location and connection pragmas (WP0 stub; WP1 owns this file and builds the SQLAlchemy engine).

The pragmas are contract A2: WAL journal, foreign keys on, 5 s busy timeout.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DATA_DIR = "/var/lib/jhp"
DB_FILENAME = "app.sqlite"
PRAGMAS = ("PRAGMA journal_mode=WAL", "PRAGMA foreign_keys=ON", "PRAGMA busy_timeout=5000")


def database_path(data_dir: str | os.PathLike[str] | None = None) -> Path:
    base = Path(data_dir if data_dir is not None else os.environ.get("JHP_DATA_DIR", DEFAULT_DATA_DIR))
    return base / DB_FILENAME


def connect(path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path) if path is not None else database_path())
    for pragma in PRAGMAS:
        connection.execute(pragma)
    return connection
