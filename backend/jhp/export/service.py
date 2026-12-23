"""Export everything to one zip, and wipe everything the app stores.

Export: manifest, one JSON-lines file per table in EXPORT_TABLES (never secrets), a tracker workbook,
and the user's files that `documents` points to (read through the symlink-safe sandbox). The zip is
registered as an `export_zip` document under JHP_DATA_DIR/blobs/exports and fetched from the normal
download endpoint. The zip is a plain file: the user must guard it.

Wipe: every row of every table, free pages overwritten (secure_delete) and the file compacted (VACUUM),
all backups and blobs, and the contents of workspace/cv and workspace/applications. master.key sits on
a read-only mount for the services and is not touched: stored keys and tokens are rows in `secrets`,
which are wiped.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import zipfile
from base64 import b64encode
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import insert, select

from contracts import CONTRACT_VERSION, tables
from contracts.api_models import DocumentCreate
from jhp import __version__
from jhp.core.redaction import forget_all_secrets, register_secret
from jhp.core.sandbox import SandboxError, open_contained
from jhp.db._time import to_text, utc_now
from jhp.db.bootstrap import Services
from jhp.db.documents_repo import locate
from jhp.db.engine import read_connection, write_transaction
from jhp.db.integration_secrets import is_public_integration, safe_config, safe_error
from jhp.export.runs import active_run_count
from jhp.export.tables import EXPORT_EXCLUDED, EXPORT_TABLES
from jhp.export.workbook import build_workbook

EXPORT_DIR = "exports"
KEEP_EXPORTS = 3
MAX_FILE_BYTES = 100 * 1024 * 1024
WORKSPACE_SUBDIRS = ("cv", "applications")
JOB_SHEET = ("job_id", "status", "company", "role", "location", "work_mode", "score_5", "url", "apply_url", "notes",
             "created_at")
CONTACT_SHEET = ("job_id", "name", "title", "email", "linkedin_url", "source")


WIPE_NOTE = ("All app data, stored keys and tokens were deleted. master.key itself lives in the jhp_secrets volume: "
             "run `docker compose down -v` to remove that volume as well.")


class RunActiveError(RuntimeError):
    """A pipeline run is queued or running; wiping underneath it would corrupt the run."""


class UnsafeDirectoryError(RuntimeError):
    """A directory the worker can write was replaced by a symlink."""


class WipeIncompleteError(RuntimeError):
    """Some files could not be removed (for example a read-only workspace); nothing is reported by name."""


def _json_default(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"base64": b64encode(value).decode("ascii")}
    raise TypeError(type(value).__name__)


@dataclass(frozen=True)
class ExportResult:
    document_id: int
    file_name: str
    rows: dict[str, int]
    files_included: int
    files_skipped: int

    def as_task_result(self) -> dict[str, Any]:
        return {"document_id": self.document_id, "file_name": self.file_name, "rows": self.rows,
                "files_included": self.files_included, "files_skipped": self.files_skipped}


def run_export(services: Services) -> ExportResult:
    config = services.config
    now = utc_now()
    _require_real_directory(config.blobs_dir)
    out_dir = config.blobs_dir / EXPORT_DIR
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _require_real_directory(out_dir)
    name = f"jhp-export-{now.strftime('%Y%m%dT%H%M%S')}.zip"
    partial = out_dir / f".{name}.part"
    rows: dict[str, int] = {}
    included = skipped = 0
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as bundle:
        for table_name in EXPORT_TABLES:
            rows[table_name] = _write_table(bundle, services, table_name)
        bundle.writestr("tracker.xlsx", _tracker_workbook(services))
        for document in services.documents.all_for_export():
            if document.kind == "export_zip":
                continue
            if _add_file(bundle, config, document.path):
                included += 1
            else:
                skipped += 1
        manifest = {"app_version": __version__, "contract_version": CONTRACT_VERSION, "exported_at": to_text(now),
                    "tables": rows, "excluded_tables": sorted(EXPORT_EXCLUDED),
                    "files_included": included, "files_skipped": skipped}
        bundle.writestr("manifest.json", json.dumps(manifest, indent=2))
    digest = hashlib.sha256(partial.read_bytes()).hexdigest()
    final = out_dir / name
    os.replace(partial, final)
    os.chmod(final, 0o600)
    _prune_exports(out_dir)
    document_id = services.documents.add(DocumentCreate(
        job_id=None, kind="export_zip", path=f"blobs/{EXPORT_DIR}/{name}", sha256=digest, size=final.stat().st_size,
        mime="application/zip"))
    services.events.append("export.done", "export", str(document_id))
    return ExportResult(document_id, name, rows, included, skipped)


def _require_real_directory(path: Path) -> None:
    """The data dir is writable by the worker only; a symlink planted as blobs/ must not redirect the export."""
    if path.is_symlink():
        raise UnsafeDirectoryError(f"{path.name} is a symlink; refusing to use it")


def _write_table(bundle: zipfile.ZipFile, services: Services, table_name: str) -> int:
    table = tables.metadata.tables[table_name]
    count = 0
    with read_connection(services.engine) as conn, bundle.open(f"tables/{table_name}.jsonl", "w") as handle:
        for row in conn.execute(select(table)):
            record = dict(row._mapping)
            if table_name == "integrations" and not is_public_integration(record["name"]):
                continue  # WP9's internal rows (oauth, state, token meta, wall/apollo state) are never exported
            if table_name == "integrations":
                record["config"] = json.dumps(safe_config(record.get("config")), sort_keys=True)
                record["last_error"] = safe_error(record.get("last_error"))
            line = json.dumps(record, default=_json_default, ensure_ascii=False, sort_keys=True)
            handle.write(line.encode("utf-8") + b"\n")
            count += 1
    return count


def _tracker_workbook(services: Services) -> bytes:
    with read_connection(services.engine) as conn:
        jobs = [[getattr(r, c) for c in JOB_SHEET]
                for r in conn.execute(select(tables.jobs).order_by(tables.jobs.c.job_id))]
        contacts = [[getattr(r, c) for c in CONTACT_SHEET]
                    for r in conn.execute(select(tables.contacts).order_by(tables.contacts.c.id))]
    return build_workbook({"Jobs": (JOB_SHEET, jobs), "Contacts": (CONTACT_SHEET, contacts)})


def _add_file(bundle: zipfile.ZipFile, config, rel: str) -> bool:
    root, relative = locate(config, rel)
    try:
        opened = open_contained(root, relative)
    except SandboxError:
        return False
    if opened.size > MAX_FILE_BYTES:
        opened.close()
        return False
    with bundle.open(f"files/{rel}", "w") as handle:
        for chunk in opened.read_chunks():
            handle.write(chunk)
    return True


def _prune_exports(out_dir: Path) -> None:
    zips = sorted(out_dir.glob("jhp-export-*.zip"), key=lambda p: p.stat().st_mtime)
    for old in zips[:-KEEP_EXPORTS]:
        old.unlink()


# ---------------------------------------------------------------------------- wipe everything

def delete_everything(services: Services, task_id: int | None = None) -> dict[str, Any]:
    """Wipe the database, the data-dir files and the workspace contents. Idempotent; safe to rerun after a crash."""
    if active_run_count(services.engine):
        raise RunActiveError("a pipeline run is active: wait for it to finish or stop it, then delete everything again")
    generation = services.secrets.access_generation()  # a wipe must not bring a revoked access token back
    _wipe_database(services)
    removed = failures = 0
    for directory in (services.config.backups_dir, services.config.blobs_dir,
                      *(services.config.workspace_dir / sub for sub in WORKSPACE_SUBDIRS)):
        done, failed = _wipe_directory(directory)
        removed, failures = removed + done, failures + failed
    forget_all_secrets()
    services.secrets.reset_keycheck()
    if generation > 1:
        services.secrets.set_access_generation(generation)
    register_secret(services.access_token, pinned=True)
    if task_id is not None:
        now = to_text(utc_now())
        with write_transaction(services.engine) as conn:  # task row = metadata, kept so the UI sees it finish
            conn.execute(insert(tables.tasks).values(
                id=task_id, kind="delete_everything", payload="{}", status="succeeded", result='{"deleted":true}',
                created_at=now, finished_at=now))
    if failures:
        raise WipeIncompleteError(f"{failures} file(s) could not be removed; check that the workspace is writable")
    return {"files_removed": removed, "note": WIPE_NOTE}


def _wipe_database(services: Services) -> None:
    raw = services.engine.raw_connection()
    try:
        driver = raw.driver_connection
        driver.execute("PRAGMA secure_delete=ON")
        driver.execute("PRAGMA foreign_keys=OFF")  # every table is emptied: the delete order is irrelevant
        driver.execute("BEGIN IMMEDIATE")  # if this raises there is nothing to roll back
        try:
            for name in tables.TABLE_OWNERS:
                driver.execute(f"DELETE FROM {name}")
            if driver.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
                driver.execute("DELETE FROM sqlite_sequence")
            driver.execute("COMMIT")
        except BaseException:
            try:
                driver.execute("ROLLBACK")
            except sqlite3.Error:
                pass  # no transaction left to roll back (the failure was COMMIT itself): keep the original error
            raise
        driver.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        driver.execute("VACUUM")
        driver.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.driver_connection.execute("PRAGMA foreign_keys=ON")
        raw.driver_connection.execute("PRAGMA secure_delete=OFF")
        raw.close()


def _wipe_directory(directory: Path) -> tuple[int, int]:
    """Remove everything inside `directory` without following symlinks. Returns (removed, failed)."""
    removed = failed = 0
    if directory.is_symlink():
        return 0, 1  # never follow it, never silently skip it: the user must look at what was planted there
    if not directory.is_dir():
        return 0, 0
    for entry in os.scandir(directory):
        try:
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)
            removed += 1
        except OSError:
            failed += 1
    return removed, failed
