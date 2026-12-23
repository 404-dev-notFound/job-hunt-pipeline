"""Open everything a service needs: key, engine, migrated database, key check, repositories."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

from sqlalchemy import Engine

from jhp.core import crypto
from jhp.core.config import AppConfig
from jhp.core.redaction import register_secret
from jhp.core.workspace import inspect_workspace
from jhp.db.contacts_repo import SqlContactsRepo
from jhp.db.documents_repo import SqlDocumentsRepo
from jhp.db.engine import create_db_engine
from jhp.db.integration_secrets import register_integration_secrets
from jhp.db.key_rotation import resolve_master_key
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.db.logs import EventLog, NetworkLog, TaskQueue
from jhp.db.migrate import upgrade_database
from jhp.db.secret_store import DbSecretStore
from jhp.db.settings_repo import SqlSettingsRepo

log = logging.getLogger("jhp.bootstrap")


@dataclass
class Services:
    config: AppConfig
    engine: Engine
    secrets: DbSecretStore
    settings: SqlSettingsRepo
    jobs: SqlJobsRepo
    contacts: SqlContactsRepo
    documents: SqlDocumentsRepo
    events: EventLog
    tasks: TaskQueue
    network_log: NetworkLog
    access_token: str = field(repr=False)

    def close(self) -> None:
        self.engine.dispose()


def open_services(config: AppConfig, *, migrate: bool = True) -> Services:
    """Raises MasterKeyError, KeyMismatchError or MigrationError (no secret material in their messages)."""
    master_key = crypto.load_master_key(config.master_key_file)
    config.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    engine = create_db_engine(config.db_path)
    try:
        if migrate:
            upgrade_database(engine, config.backups_dir)
        master_key = resolve_master_key(engine, config.master_key_file, master_key)
        secrets = DbSecretStore(engine, master_key)
        secrets.ensure_keycheck()
    except BaseException:
        engine.dispose()
        raise
    access_token = crypto.access_token(master_key, secrets.access_generation())
    register_secret(access_token, pinned=True)
    register_integration_secrets(engine)
    status = inspect_workspace(config.workspace_dir)
    if status.hint:
        log.warning("workspace: %s", status.hint)
    if os.name == "posix" and config.db_path.exists():
        config.db_path.chmod(0o600)
    return Services(
        config=config, engine=engine, secrets=secrets, settings=SqlSettingsRepo(engine), jobs=SqlJobsRepo(engine),
        contacts=SqlContactsRepo(engine), documents=SqlDocumentsRepo(engine), events=EventLog(engine),
        tasks=TaskQueue(engine), network_log=NetworkLog(engine), access_token=access_token)
