# Quickstart

How to install, back up and remove the app on Windows (WSL 2), macOS and Linux. The [README](../README.md) has the
short version and explains what the app does.

## Requirements

- Docker Desktop (Windows via WSL2, macOS) or Docker Engine with the compose plugin (Linux).
  Minimum Docker Engine 26.0 (API 1.45) and Docker Compose 2.26.0: the stack mounts single
  secret files with `volume.subpath`, which older versions reject. Mounting a single *file* this
  way is verified on Engine 29.9.3; on Engine 26-29.8 it is UNVERIFIED.
- About 5 GB of free disk: the images take 1.7 GB, and building them yourself needs the rest.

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

The README lists every step to [remove everything](../README.md#back-up-upgrade-remove), including the `workspace`
folder, which these commands do not touch.

## Back up and restore

A full backup needs three things: the volume with your data, the volume with the encryption key, and the `workspace`
folder. The backup file holds your data **and** the key that opens it, so store it somewhere safe.

Run these commands in the project folder. In Windows PowerShell they work as written. In Git Bash, put
`MSYS_NO_PATHCONV=1` in front of each `docker run`.

```
docker compose stop
docker run --rm -v jhp_jhp_data:/b/jhp_data:ro -v jhp_jhp_secrets:/b/jhp_secrets:ro -v "${PWD}:/out" debian:trixie-slim tar czf /out/jhp-backup.tgz -C /b .
docker compose start
```

Move `jhp-backup.tgz` out of the project folder and copy the `workspace` folder next to it.

To restore on a new computer, or after `docker compose down -v`, put `workspace` and `jhp-backup.tgz` back in the
project folder and run:

```
docker compose create
docker run --rm -v jhp_jhp_data:/b/jhp_data -v jhp_jhp_secrets:/b/jhp_secrets -v "${PWD}:/in:ro" debian:trixie-slim tar xzpf /in/jhp-backup.tgz -C /b
docker compose up -d --wait
```

Restore only into empty volumes, and always restore both together. The app refuses to start when the key does not
belong to the data. Your old login link works again after a restore.

## Keep the key in your own folder (Linux)

By default the encryption key lives in the Docker volume `jhp_secrets`. On Linux you can keep it in a folder of your
choice instead, for example on an encrypted disk. Do this before the first start:

1. Create the folder. Only the app's user may read it:

   ```
   sudo install -d -o 10001 -g 10001 -m 0700 /srv/jhp-secrets
   ```

2. Create `compose.override.yaml` in the project folder. Docker Compose reads it by itself, and git ignores it:

   ```yaml
   volumes:
     jhp_secrets:
       driver: local
       driver_opts:
         type: none
         o: bind
         device: /srv/jhp-secrets
   ```

3. Start the app as usual. It creates `master.key` and `scanner.token` in that folder.

`docker compose down -v` does not delete files in your own folder. Delete them yourself when you remove the app.

This does not work with a Windows or macOS folder: file permissions there look open to everyone, and the app refuses
a key that others can read.
