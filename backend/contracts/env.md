# Environment variables and secret names (contract A1)

Machine-readable twin: `contracts/env.py` (`ENV_VARS`, crypto parameters) and
`contracts/models.py` (`SECRET_NAMES`). A test fails when the two disagree.

## Environment variables

Environment variables hold paths, URLs and switches only. They never hold a key,
token or password.

| Name | Default | Used by | Meaning |
|---|---|---|---|
| `JHP_DATA_DIR` | `/var/lib/jhp` | api, worker | Named volume `jhp_data`: `app.sqlite` (+WAL), `backups/`, `blobs/` |
| `JHP_SECRETS_DIR` | `/run/jhp-secrets` | init (rw), api, worker (ro) | Named volume `jhp_secrets` |
| `JHP_MASTER_KEY_FILE` | `/run/jhp-secrets/master.key` | init, api, worker | 32 random bytes, mode 0400, uid 10001, created once by `init` |
| `JHP_SCANNER_TOKEN_FILE` | `/run/jhp-secrets/scanner.token` | init, worker, scanner | 32 random bytes as hex; the scanner mounts this single file only |
| `JHP_SPOOL_DIR` | `/var/spool/jhp` | worker, render | Named volume `jhp_spool` (`in/`, `work/`, `out/`) |
| `JHP_WORKSPACE_DIR` | `/workspace` | api (ro), worker (rw) | Bind mount of `./workspace` |
| `JHP_PUBLIC_ORIGIN` | `http://127.0.0.1:8765` | api | The app's own origin; `http://localhost:8765` is also accepted |
| `JHP_SCANNER_URL` | `http://scanner:8080` | worker | Scanner sidecar on the internal `core` network |
| `JHP_OLLAMA_URL` | `http://host.docker.internal:11434` | worker | Local Ollama, triage tier only, used only when chosen |
| `JHP_CLAUDE_BRIDGE_URL` | empty (off) | worker | EXPERIMENTAL: loopback bridge to the host's own `claude` CLI (`contrib/claude-bridge`); set only by `compose.claude-bridge.yml` |
| `JHP_EXTENSION_ID` | empty (contract and `jhp/core/config.py`); `compose.yaml` defaults it to `hogeicidbjdfgomkbbgefmkfeedfdpdn` when UNSET | api | Extension id derived from the public key committed in `extension/public-key.pem`. Unset or empty outside compose refuses every extension origin (fail closed). In compose, unset gives the shipped id and `JHP_EXTENSION_ID=` (empty) turns the extension off. A token still needs minting and the T2 tier is off by default |
| `JHP_LOG_LEVEL` | `info` | all | `debug`, `info`, `warning`, `error` |
| `JHP_ENV` | `prod` | all | `prod` or `test` (test enables the recorded fake LLM provider) |

The api accepts requests only when `Host` is `127.0.0.1:8765` or `localhost:8765`.
Services run as uid/gid 10001.

## Secret names (`secrets.name`)

| Name | Holds |
|---|---|
| `ai:anthropic` | Anthropic API key (default AI provider) |
| `ai:gemini` | Google Gemini API key (alternate provider) |
| `ai:openai_compatible` | OpenAI-compatible API key with its user-selected origin stored in the encrypted value |
| `apollo` | Apollo API key (optional) |
| `gmail:client_id` | OAuth client id of the user's own Google Cloud "Desktop app" client |
| `gmail:client_secret` | OAuth client secret of that client |
| `gmail:refresh_token` | Gmail refresh token with `gmail.readonly` and optional user-authorized `gmail.send` |
| `gmail:followup_refresh_token` | Internal token from a grant that included follow-up sending |
| `claude_bridge_token` | Token the app presents to the user-run Claude CLI bridge (AI provider `claude_cli`, WP12) |
| `gmail:oauth_pending` | Internal: PKCE verifier and one-time OAuth code between the Gmail callback and the exchange task; deleted after use, never listed or accepted by `/api/secrets` |

Encryption: AES-256-GCM. Key = HKDF-SHA256(master.key, info=`jhp/secrets/v1`).
Nonce: 12 random bytes per write. AAD = `secrets|<name>|v<key_version>`
(`contracts.env.secrets_aad`), so a ciphertext copied to another row does not decrypt.

Ingest tokens are not secrets: only their SHA-256 hash is stored, in `ingest_tokens`.

Secret values never appear in environment variables, the compose file, logs,
exports, server-sent events or `run_steps`; the API accepts them write-only and
returns `last4` only.
