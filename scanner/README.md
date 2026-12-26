# Scanner sidecar

Node 22 service that fetches public job postings for the local app (contract A5,
`backend/contracts/scanner.schema.json`). It runs on the internal `core` network, has no database access and holds
exactly one secret: the scanner token file. All of its egress goes through one hardened transport.

## HTTP surface

Every `/v1/*` route needs the `X-Scanner-Token` header (constant-time compare, checked before the body is read).

| Route | Purpose |
|---|---|
| `GET /healthz` | liveness, no token |
| `GET /v1/providers` | `[{id, version}]` of the shipped providers |
| `POST /v1/scan` | `application/x-ndjson`: `net` (every request, host only), `job`, one `source_result` per source, final `summary`. A failing source never fails the run. Lines are capped at 1 MiB measured in UTF-8 bytes |
| `POST /v1/fetch-posting` | one user-supplied posting URL: JSON-LD `JobPosting`, else the element marked as the description, else page text (trust flag `whole_page`); Oracle Recruiting Cloud and Greenhouse boards through their public API; plus `fetch_meta` (final URL, robots state, hosts) |
| `POST /v1/liveness` | `live` / `expired` / `uncertain`; `expired` only on explicit closure evidence (ATS 404, HTTP 404/410, a closure banner) |

## Security model

- `lib/ip-guard.mjs`: loopback, RFC 1918, link-local and metadata, CGNAT, ULA, mapped/NAT64/6to4/Teredo IPv6, `host.docker.internal`, single-label and internal-suffix names, every IP literal.
- `lib/transport.mjs`: https and port 443 only, no credentials; every dial goes through a lookup hook that validates all answers (DNS rebinding cannot swap the address); redirects are never followed by the HTTP stack (`follow` re-validates each hop); body cap on the decoded stream (gzip/brotli bombs abort); content-type allowlist; per-request timeout plus a per-source abort; one request at a time per host, at least 1 s apart.
- `lib/posting-detail.mjs`: where the text of one posting is (marked element, vendor API). Used by the pipeline to read postings that were listed without a text.
- `lib/robots.mjs` + `vendor/lib/robots-check.mjs`: RFC 9309, fail closed. Providers that read a careers site itself are gated before every request (pages and JSON); a robots.txt that cannot be read right now is reported as `network`, not as a refusal; fetch-posting and liveness honour it too.
- Providers are vendored and read as data: every field is capped, tag-stripped and schema-checked before it is written (`lib/map-job.mjs`). User-Agent: `JobHuntPipeline-Scanner/1.0 (+repo URL)`, never a browser string.
- `tools/lint.mjs` (part of `npm test`) fails on suppression comments and on shipped code that spawns processes, evals, writes files, reads the environment or disables TLS verification.

`vendor/VENDOR.md` lists the upstream files and every change made to them.

## Tests

```
cd scanner
npm ci
npm test            # lint + all node tests, no network (local servers and saved fixtures only)
npm run licenses    # licence allow-list over package-lock.json
```

Backend conformance (the Python contract models parse the Node stream): `cd backend && python -m pytest tests/sources`.

Seeds tooling (`tools/seeds.mjs`) is described in `seeds/README.md`.

## Environment

`JHP_SCANNER_TOKEN_FILE` (default `/run/jhp-secrets/scanner.token`), `JHP_SCANNER_PORT` (default 8080).
