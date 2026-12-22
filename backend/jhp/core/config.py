"""Environment-driven configuration (contract A1). Env vars hold paths, URLs and switches only, never secrets."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from contracts.env import ENV_VARS, PUBLIC_ORIGINS

LOG_LEVELS = ("debug", "info", "warning", "error")
ENVIRONMENTS = ("prod", "test")
EXTENSION_ID_PATTERN_LEN = 32  # Chromium extension ids are 32 chars a-p
# The id derived from the public key committed in extension/manifest.json. Used when JHP_EXTENSION_ID is UNSET;
# an explicitly empty value still refuses every extension origin.
DEFAULT_EXTENSION_ID = "hogeicidbjdfgomkbbgefmkfeedfdpdn"


class ConfigError(ValueError):
    """An environment value is unusable; the message never contains secret material."""


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path
    secrets_dir: Path
    master_key_file: Path
    workspace_dir: Path
    public_origin: str
    extension_id: str
    log_level: str
    env: str

    @property
    def allowed_origins(self) -> tuple[str, ...]:
        """The app's own origin plus the localhost twin on the same port."""
        origins = {self.public_origin}
        for candidate in PUBLIC_ORIGINS:
            if candidate.rsplit(":", 1)[1] == self.public_origin.rsplit(":", 1)[1]:
                origins.add(candidate)
        return tuple(sorted(origins))

    @property
    def allowed_hosts(self) -> tuple[str, ...]:
        return tuple(sorted(origin.split("://", 1)[1] for origin in self.allowed_origins))

    @property
    def extension_origin(self) -> str | None:
        """chrome-extension://<id>, or None when JHP_EXTENSION_ID is empty (every extension origin is refused)."""
        return f"chrome-extension://{self.extension_id}" if self.extension_id else None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.sqlite"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def blobs_dir(self) -> Path:
        return self.data_dir / "blobs"


def _default(name: str) -> str:
    return ENV_VARS[name].default


def _valid_origin(value: str) -> str:
    if value not in PUBLIC_ORIGINS and not (value.startswith("http://127.0.0.1:") or value.startswith("http://localhost:")):
        raise ConfigError("JHP_PUBLIC_ORIGIN must be a loopback http origin")
    return value


def load_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    """Read the A1 variables. No filesystem access happens here."""
    env = os.environ if environ is None else environ
    secrets_dir = Path(env.get("JHP_SECRETS_DIR", _default("JHP_SECRETS_DIR")))
    key_default = str(secrets_dir / "master.key")
    log_level = env.get("JHP_LOG_LEVEL", _default("JHP_LOG_LEVEL")).lower()
    mode = env.get("JHP_ENV", _default("JHP_ENV")).lower()
    if log_level not in LOG_LEVELS:
        raise ConfigError("JHP_LOG_LEVEL must be one of " + ", ".join(LOG_LEVELS))
    if mode not in ENVIRONMENTS:
        raise ConfigError("JHP_ENV must be prod or test")
    extension_id = env.get("JHP_EXTENSION_ID", DEFAULT_EXTENSION_ID).strip()
    if extension_id and not (len(extension_id) == EXTENSION_ID_PATTERN_LEN and set(extension_id) <= set("abcdefghijklmnop")):
        raise ConfigError("JHP_EXTENSION_ID is not a valid Chromium extension id")
    return AppConfig(
        data_dir=Path(env.get("JHP_DATA_DIR", _default("JHP_DATA_DIR"))),
        secrets_dir=secrets_dir,
        master_key_file=Path(env.get("JHP_MASTER_KEY_FILE", key_default)),
        workspace_dir=Path(env.get("JHP_WORKSPACE_DIR", _default("JHP_WORKSPACE_DIR"))),
        public_origin=_valid_origin(env.get("JHP_PUBLIC_ORIGIN", _default("JHP_PUBLIC_ORIGIN"))),
        extension_id=extension_id,
        log_level=log_level,
        env=mode,
    )
