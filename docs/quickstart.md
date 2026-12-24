# Quickstart (developer preview)

Status: the stack starts and every service answers its health check, but the
features are still being built. WP10 turns this page into the full fresh-machine
guide for Windows (WSL2), macOS and Linux.

## Requirements

- Docker Desktop (Windows via WSL2, macOS) or Docker Engine with the compose plugin (Linux).
  Minimum Docker Engine 26.0 (API 1.45) and Docker Compose 2.26.0: the stack mounts single
  secret files with `volume.subpath`, which older versions reject. Mounting a single *file* this
  way is verified on Engine 29.9.3; on Engine 26-29.8 it is UNVERIFIED.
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
`sudo chown -R 10001:10001 workspace`. Docker Desktop on Windows and macOS needs nothing here: it shows the folder
as owned by root inside the containers and lets them write to it.

The `Makefile` has the same commands (`make up`, `make down`, `make logs`).

## What runs

| Service | Image | Network | Holds |
|---|---|---|---|
| `init` | app | none | creates `master.key` and `scanner.token` once, then exits |
| `edge` | edge | `front` + `apinet` | the only published port, `127.0.0.1:8765`; relays raw TCP to the api, holds nothing |
| `api` | app | `apinet` (internal) | the web app and API; no network route out (internal network), `master.key` only |
| `worker` | app | `core` (internal) + `egress` | scheduler and pipeline; the only Python service with internet |
| `scanner` | scanner | `core` (internal) + `egress` | fetches public postings; sees only its own token |
| `render` | render | none | compiles LaTeX from the spool volume |

The api's "no outbound calls" is enforced by the network (`apinet` is `internal: true`) and,
as a second layer, by `scripts/check_egress.py` in CI. Caveat on Docker Desktop: containers that
do have internet (worker, scanner) can also reach the published port through the host gateway
(`host.docker.internal`), so the app must not trust a request just because it reached
`127.0.0.1:8765`. See `docs/threat-model.md`.

All services run as a non-root user with a read-only root filesystem, no Linux
capabilities and `no-new-privileges`. Data lives in the named volumes `jhp_data`,
`jhp_secrets` and `jhp_spool`; your CV and generated files live in `./workspace`.

Never change the port line to `0.0.0.0:8765`: that would expose your CV and keys to your network.

## Stop and remove

```
docker compose down        # stop, keep your data
docker compose down -v     # stop and delete all app data and keys
```
