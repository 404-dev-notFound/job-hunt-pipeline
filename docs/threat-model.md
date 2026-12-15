# Local stack threat model (compose topology)

Scope: the containers started by `compose.yaml`. Checked by `tests/test_compose_policy.py`,
`scripts/check_egress.py` and the runtime smoke step of the `container-build` CI job.

## Who can talk to whom

| From \ To | api | worker | scanner | render | internet |
|---|---|---|---|---|---|
| host browser | yes, via `127.0.0.1:8765` only | no | no | no | n/a |
| api | - | no (no shared network) | no (no shared network) | no | blocked by policy (see residuals) |
| worker | no | - | yes (`core`, token) | files in `jhp_spool` only | yes (`egress`) |
| scanner | no | answers worker only | - | no | yes (`egress`) |
| render | no | no | no | - | no (`network_mode: none`) |

The api hands outbound work to the worker by queueing a row in the shared database
(`tasks`); it never opens a connection to another container.

## Secrets per container

- `init`: writes `master.key` and `scanner.token` once (no network).
- `api`: `master.key` only (single-file `volume.subpath` mount, read-only).
- `worker`: the whole `jhp_secrets` volume, read-only.
- `scanner`: `scanner.token` only (single-file mount, read-only).
- `render`: none.

## Residual risks

1. **Docker Desktop host gateway.** On Docker Desktop (Windows, macOS), a container on the
   `egress` network can reach services published on the host through `host.docker.internal` or
   the VM gateway (for example `192.168.65.254`). The worker and the scanner can therefore reach
   the published api port, and a `Host`/`Origin` header can be forged from a container. A
   compromised scanner could call api routes. **WP1 must require an access token on every data
   route** (anything beyond `/healthz`); the Host/Origin/CSRF guards alone do not stop this path.
2. **api egress.** Until the api runs on an internal-only network behind a forwarder, its
   "no outbound calls" property rests on `scripts/check_egress.py` (code policy) plus review.
3. **Workspace symlinks.** The worker can write `./workspace`, which the api serves read-only. WP1
   must resolve every served path with realpath containment and open with `O_NOFOLLOW`, so a
   planted symlink cannot expose `master.key` or other files.
4. **Key next to the data.** `master.key` lives in a named volume on the same machine as the
   database; it protects copied databases and exports, not a local attacker with Docker access.
