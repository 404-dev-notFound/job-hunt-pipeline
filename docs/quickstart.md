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

Then print your login link and open it in your browser:

```
docker compose exec api python -m jhp.access_main
```

The link signs this browser in. The app removes the token from the address bar at once and never stores it in the page.

On Linux the containers run as uid 10001, so give them the workspace folder once:
`sudo chown -R 10001:10001 workspace`. Docker Desktop on Windows and macOS needs nothing here: it shows the folder
as owned by root inside the containers and lets them write to it.

The `Makefile` has the same commands (`make up`, `make down`, `make logs`).

## The setup wizard

The first visit opens the setup wizard (`/#/setup`). It takes about ten minutes. Every finished step is saved on your
computer, so you can close the page and continue later.

| Step | What you do | Needed? |
|---|---|---|
| Welcome | read what the app never does (it never applies or sends anything) and accept the privacy points | yes |
| AI provider | choose Anthropic, Gemini or Ollama, save your key, set spend limits, test the key | yes |
| Apollo contacts | add an Apollo key | optional |
| Your CV | upload a PDF, Word or LaTeX file (or paste LaTeX), then confirm, edit or remove each fact | needed before the first run |
| Jobs you want | job titles, locations, languages, keywords, work permit note | yes |
| Schedule | choose the run times; nothing runs by itself until the last step | yes |
| Job sources | switch regions or single employers on and off, add an employer's careers page | optional |
| Gmail alerts, Browser extension | connect them, or skip | optional |
| Check and run | check everything, start the first run, switch the schedule on | |

Good to know:

- A Claude subscription is not an API key. The experimental bridge for subscriptions is under "Advanced" and is off by
  default; read [CLAUDE_BRIDGE.md](CLAUDE_BRIDGE.md) first.
- Your key is write-only: after you save it, the page shows only its last four characters.
- Ollama only does the first quick screening. Reading your CV and writing documents need Anthropic or Gemini.
- Jobs that need your decision are not prepared by themselves, for example when you wrote a work permit note and the
  posting does not mention sponsorship. You find them on the Jobs page.
- You can open the wizard again at any time at `http://127.0.0.1:8765/#/setup`.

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
