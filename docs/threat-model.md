# Local stack threat model (compose topology)

Scope: the containers started by `compose.yaml`. Checked by `tests/test_compose_policy.py`,
`scripts/check_egress.py` and the runtime smoke step of the `container-build` CI job.

## Who can talk to whom

| From \ To | api | worker | scanner | render | internet |
|---|---|---|---|---|---|
| host browser | via `edge` on `127.0.0.1:8765` only | no | no | no | n/a |
| edge | raw TCP relay on `apinet` | no | no | no | no route used (on `front` only to publish the port) |
| api | - | no | no | no | **no route**: `apinet` is `internal: true` (verified: `Network is unreachable` for the internet and the Docker Desktop gateway) |
| worker | no | - | yes (`core`, token) | files in `jhp_spool` only | yes (`egress`) |
| scanner | no | answers worker only | - | no | yes (`egress`) |
| render | no | no | no | - | no (`network_mode: none`) |

Docker cannot publish ports from an internal network, so `edge` (a 3 MB static Go TCP relay
built from `edge/`, no HTTP parsing, no files, no secrets) is the only container on `front`
and forwards to the api on `apinet`. The api hands outbound work to the worker by queueing a
row in the shared database (`tasks`); it never opens a connection. `scripts/check_egress.py`
stays as defence in depth.

## Secrets per container

- `init`: writes `master.key` and `scanner.token` once (no network).
- `api`: `master.key` only (single-file `volume.subpath` mount, read-only).
- `worker`: the whole `jhp_secrets` volume, read-only.
- `scanner`: `scanner.token` only (single-file mount, read-only).
- `render`, `edge`: none.

## Residual risks

1. **Docker Desktop host gateway.** On Docker Desktop (Windows, macOS), a container on the
   `egress` network can reach services published on the host through `host.docker.internal` or
   the VM gateway (for example `192.168.65.254`). The worker and the scanner can therefore reach
   the published api port, and a `Host`/`Origin` header can be forged from a container. A
   compromised scanner could call api routes. **WP1 must require an access token on every data
   route** (anything beyond `/healthz`); the Host/Origin/CSRF guards alone do not stop this path.
2. **edge is on a normal bridge.** It could reach out if its code were changed; it is a
   reviewed 90-line relay in a `scratch` image with no shell, so that would take a code change.
3. **Workspace symlinks.** The worker can write `./workspace`, which the api serves read-only. WP1
   must resolve every served path with realpath containment and open with `O_NOFOLLOW`, so a
   planted symlink cannot expose `master.key` or other files.
4. **Key next to the data.** `master.key` lives in a named volume on the same machine as the
   database; it protects copied databases and exports, not a local attacker with Docker access.
5. **LaTeX templates.** In `render`, TeX runs as the same user (uid 10001) that owns the spool with waiting documents.
   A second user would need a Linux capability or one container per document. The screening in `render/texpolicy.py`,
   the engine flags, a build folder per request and the check of the finished PDF block every known way to read another
   request's file, but a hostile template with an unknown bypass could show part of another waiting document of the
   same person. The owner accepted this for the first release; the README tells users to use only templates they trust.
