"""Environment variable and secret-name registry (contract A1). Documented in contracts/env.md.

Environment variables only ever hold paths, URLs and switches. Secret values
live encrypted in the `secrets` table (names in models.SECRET_NAMES) or in files
under JHP_SECRETS_DIR; they never appear in env vars, the compose file, logs,
exports, SSE or run_steps.
"""
from __future__ import annotations

from dataclasses import dataclass

from contracts.models import SECRET_NAMES

SERVICES = frozenset({"init", "api", "worker", "scanner", "render"})


@dataclass(frozen=True)
class EnvVar:
    name: str
    default: str
    used_by: tuple[str, ...]
    description: str
    secret_value: bool = False  # always False: a registry entry holding a secret value fails the contract test


ENV_VARS: dict[str, EnvVar] = {
    v.name: v
    for v in (
        EnvVar("JHP_DATA_DIR", "/var/lib/jhp", ("api", "worker"),
               "Named volume jhp_data: app.sqlite (+WAL), backups/, blobs/."),
        EnvVar("JHP_SECRETS_DIR", "/run/jhp-secrets", ("init", "api", "worker"),
               "Named volume jhp_secrets; read-only except for init."),
        EnvVar("JHP_MASTER_KEY_FILE", "/run/jhp-secrets/master.key", ("init", "api", "worker"),
               "32 random bytes, mode 0400, uid 10001, created once by init."),
        EnvVar("JHP_SCANNER_TOKEN_FILE", "/run/jhp-secrets/scanner.token", ("init", "worker", "scanner"),
               "32 random bytes as hex; the scanner gets this single file only."),
        EnvVar("JHP_SPOOL_DIR", "/var/spool/jhp", ("worker", "render"),
               "Named volume jhp_spool with in/, work/, out/ (render spool protocol)."),
        EnvVar("JHP_WORKSPACE_DIR", "/workspace", ("api", "worker"),
               "Bind mount ./workspace: read-only for api, read-write for worker."),
        EnvVar("JHP_PUBLIC_ORIGIN", "http://127.0.0.1:8765", ("api",),
               "The app's own origin; http://localhost:8765 is also accepted."),
        EnvVar("JHP_SCANNER_URL", "http://scanner:8080", ("worker",),
               "Scanner sidecar on the internal core network."),
        EnvVar("JHP_OLLAMA_URL", "http://host.docker.internal:11434", ("worker",),
               "Local Ollama, used only when the user picks it (triage tier only)."),
        EnvVar("JHP_CLAUDE_BRIDGE_URL", "", ("worker",),
               "EXPERIMENTAL claude CLI bridge on the host (contrib/claude-bridge); empty = off. Set only by compose.claude-bridge.yml."),
        EnvVar("JHP_EXTENSION_ID", "", ("api",),
               "Chromium extension id derived from the committed public key (extension/public-key.pem). The contract "
               "default is EMPTY (fail closed: every extension origin refused); compose.yaml defaults it to the "
               "shipped extension's id."),
        EnvVar("JHP_LOG_LEVEL", "info", ("init", "api", "worker", "scanner", "render"),
               "debug, info, warning or error."),
        EnvVar("JHP_ENV", "prod", ("init", "api", "worker", "scanner", "render"),
               "prod or test (test enables the recorded fake LLM provider)."),
    )
}

PUBLIC_ORIGINS: tuple[str, ...] = ("http://127.0.0.1:8765", "http://localhost:8765")
ALLOWED_HOSTS: tuple[str, ...] = ("127.0.0.1:8765", "localhost:8765")
SERVICE_UID = 10001

# Secret encryption parameters (WP1 implements them; values are part of the contract).
SECRETS_CIPHER = "AES-256-GCM"
SECRETS_HKDF_HASH = "SHA-256"
SECRETS_HKDF_INFO = b"jhp/secrets/v1"
SECRETS_NONCE_BYTES = 12
MASTER_KEY_BYTES = 32
SCANNER_TOKEN_BYTES = 32

# Ingest tokens (A6): 256-bit random, base64url without padding, shown once, stored only as SHA-256.
# The fixed prefix lets log redaction and secret scanners recognise a leaked token.
INGEST_TOKEN_PREFIX = "jhp_it_"
INGEST_TOKEN_BYTES = 32
INGEST_TOKEN_PATTERN = r"^jhp_it_[A-Za-z0-9_-]{43}$"


def secrets_aad(name: str, key_version: int) -> bytes:
    """Associated data binding a ciphertext to its row: `secrets|<name>|v<key_version>`."""
    if name not in SECRET_NAMES:
        raise ValueError(f"unknown secret name {name!r}")
    if key_version < 1:
        raise ValueError("key_version starts at 1")
    return f"secrets|{name}|v{key_version}".encode("ascii")
