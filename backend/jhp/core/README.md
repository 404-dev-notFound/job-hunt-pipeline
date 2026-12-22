# jhp core, db, export and api guards (WP1)

What lives here: environment config, envelope encryption of API keys, log redaction, the symlink-safe
file sandbox (`core`); the SQLite engine, Alembic migrations, the repositories behind the ports in
`contracts/ports.py` (`db`); export-everything and delete-everything (`export`); the FastAPI app with its
guards and the WP1 routers (`api`).

## Run the tests

```
python -m pip install --require-hashes --no-deps -r backend/requirements-lock.txt
python -m pip install -r requirements-dev.txt
cd backend
python -m pytest -m "not slow" --cov --cov-fail-under=88      # whole backend
python -m pytest tests/core tests/db tests/api_core tests/export   # WP1 only
python -m pytest -m slow tests/db/test_wal_stress.py              # two-process WAL stress
```

The symlink, FIFO and permission tests need Linux (they skip where the OS cannot create symlinks or
when run as root); CI runs them.

## Access token (every `/api/*` route except ingest, `POST /api/session` and `/healthz`)

The token is derived from `master.key` (HKDF), so the scanner, which never holds the key, cannot
compute it even though on Docker Desktop it can reach the published port and forge `Host` and `Origin`.

```
docker compose exec api python -m jhp.access_main    # prints http://127.0.0.1:8765/#access=<token>
```

The UI reads `#access=` from the URL fragment and calls `POST /api/session {"token": ...}` to get an
HttpOnly **SameSite=Strict** cookie (needed for downloads and the SSE stream); scripts may send
`X-Access-Token` instead.

For WP9: because the cookie is Strict, the browser does not send it on the cross-site redirect back from
Google. The Gmail OAuth callback must therefore authenticate by its single-use, short-TTL, server-stored
`state` (+ PKCE verifier), not by the cookie, and then redirect into the app.

The token is deterministic (HKDF of `master.key` and a generation counter), so logging out only clears the
cookie. To revoke every issued token and cookie:

```
docker compose exec api python -m jhp.access_main --rotate && docker compose restart api
```

## Secrets at rest

AES-256-GCM, key = HKDF-SHA256(master.key, `jhp/secrets/v1`), 12-byte random nonce, AAD
`secrets|<name>|v<key_version>`. A key-check row in `secrets` (name `_keycheck`) makes the api refuse to
start when a new `master.key` meets old data (lost `jhp_secrets` volume). Values are write-only over HTTP
(`last4` only) and never appear in logs, exports or the event log.

## Database

`jhp/db/migrations/versions/0001_initial.py` carries the frozen DDL of `contracts/schema.sql`; a test
asserts the migrated schema equals it. A database behind head is backed up to `JHP_DATA_DIR/backups`
(online backup API, last 5 kept) before migrating, and integrity-checked before and after.
