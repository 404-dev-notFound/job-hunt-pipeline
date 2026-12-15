# Quickstart (developer preview)

Status: the stack starts and every service answers its health check, but the
features are still being built. WP10 turns this page into the full fresh-machine
guide for Windows (WSL2), macOS and Linux.

## Requirements

- Docker Desktop (Windows via WSL2, macOS) or Docker Engine with the compose plugin (Linux).
- About 1.5 GB of free disk for the images.

## Start

```
git clone https://github.com/404-dev-notFound/job-hunt-pipeline.git
cd job-hunt-pipeline
mkdir -p workspace/cv workspace/applications
docker compose up -d --wait
```

Then open http://127.0.0.1:8765 (today only `/healthz` answers).

On Linux the containers run as uid 10001, so give them the workspace folder once:
`sudo chown -R 10001:10001 workspace`.

The `Makefile` has the same commands (`make up`, `make down`, `make logs`).

## What runs

| Service | Image | Network | Holds |
|---|---|---|---|
| `init` | app | none | creates `master.key` and `scanner.token` once, then exits |
| `api` | app | `front` + `core` (internal) | port `127.0.0.1:8765` only, makes no outbound calls |
| `worker` | app | `core` + `egress` | scheduler and pipeline; the only Python service with internet |
| `scanner` | scanner | `core` + `egress` | fetches public postings; sees only its own token |
| `render` | render | none | compiles LaTeX from the spool volume |

All services run as a non-root user with a read-only root filesystem, no Linux
capabilities and `no-new-privileges`. Data lives in the named volumes `jhp_data`,
`jhp_secrets` and `jhp_spool`; your CV and generated files live in `./workspace`.

Never change the port line to `0.0.0.0:8765`: that would expose your CV and keys to your network.

## Stop and remove

```
docker compose down        # stop, keep your data
docker compose down -v     # stop and delete all app data and keys
```
