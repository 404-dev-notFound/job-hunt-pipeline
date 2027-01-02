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
- `lib/transport.mjs`: https and port 443 only, no credentials; every dial goes through a lookup hook that validates all answers (DNS rebinding cannot swap the address); redirects are never followed by the HTTP stack (`follow` re-validates each hop); body cap on the decoded stream (gzip/brotli bombs abort); content-type allowlist; per-request timeout plus a per-source abort; one request at a time per host, at least 1 s apart; after a 429 the host gets no request until its `Retry-After` has passed.
- `lib/posting-detail.mjs`: where the text of one posting is (marked element, vendor API). Used by the pipeline to read postings that were listed without a text.
- `lib/robots.mjs` + `vendor/lib/robots-check.mjs`: RFC 9309, fail closed. Providers that read a careers site itself are gated before every request (pages and JSON); a robots.txt that cannot be read right now is reported as `network`, not as a refusal; fetch-posting and liveness honour it too.
- Providers are vendored and read as data: every field is capped, tag-stripped and schema-checked before it is written (`lib/map-job.mjs`). User-Agent: `JobHuntPipeline-Scanner/1.0 (+repo URL)`, never a browser string.
- `tools/lint.mjs` (part of `npm test`) fails on suppression comments and on shipped code that spawns processes, evals, writes files, reads the environment or disables TLS verification.

`vendor/VENDOR.md` lists the upstream files and every change made to them.

## How much of a board is read

A scan reads every board to its end. These bounds stop a walk early (`lib/scan-limits.mjs` unless noted):

| Limit | Value | Reported as `truncation_reason` |
|---|---|---|
| requests per source, retries included | 150 | `request-budget` |
| requests per host, or per shared platform (all `*.myworkdayjobs.com` tenants together), per scan | 600 | `host-budget` |
| requests per scan | 5000 | `run-budget` |
| time per scan (`budget_s` of the request; the worker sends 1200 s) | up to 3600 s | `run-budget` |
| time per source: no new page after 240 s, aborted at 300 s | 300 s | `time-budget` |
| postings per source | 5000 | `posting-cap` |
| pages of one board | see below | `page-cap` |
| size of one response | see below | `response-too-large` |
| the host limited requests | stop after two 429 responses per source | `rate-limited` |
| Oracle listings are ordered newest first and a whole page falls outside the window | at least two fully dated pages | `recent-window` |
| a later page failed (what was read before it is kept) | 2 or 3 retries | `fetch-error` |
| the source repeats a page before its own total | | `page-repeat` |

robots.txt is read once per host on top of these. With the 1 s pacing, one host never sees more than one request per second.

Every `source_result` line carries `truncated`, `truncation_reason` (only when truncated), `pages_read` (answers
received) and `postings_found` (unique postings on the board). `count` is the postings sent, after `since_days`. A cut
board has status `partial`. The worker names those sources in the run note. A source that failed also says why in
`error_code` (`ENOTFOUND`, `robots_disallow`).

Per provider. "Config" is a key of the source's entry:

| Provider | How it pages | Page limit | Config |
|---|---|---|---|
| greenhouse, recruitee, pinpoint, workable | whole board in one response, up to 8 MiB (Greenhouse falls back to a list without texts) | none | |
| lever | whole board in one response, up to 8 MiB, else slices of 100 | 30 slices, 12 MiB kept | |
| ashby | whole board in one response, up to 16 MiB, else the embed list | none | |
| teamtailor | feed of 100, then `offset` | 50 | |
| workday | 20 a page, newest first; stops at the first page older than `since_days`; boards over 2000 are split by facet | 100, 5 times that when split | `max_pages` up to 1500 |
| oraclecloud | 200 a page | 25, up to 100 to cover the reported total | `max_pages` up to 100 |
| smartrecruiters | 100 a page | 50 | `max_pages` up to 100 |
| phenom | 100 a page | 50 | `max_pages` up to 300 |
| amazon | 100 a page | 20, up to 100 to cover the reported total | |
| eightfold | 10 a page | 200 | `max_pages` up to 1000 |
| avature | 6 a page | 150 | `max_pages` up to 200 |
| radancy | up to 100 a page | 200 pages, 5000 postings | `max_pages`, `max_jobs` |
| successfactors | tiles as served, or 10 a page per language (16 languages at most) | 150, or 100 per language; 5000 postings | `max_pages`, `max_jobs` |
| google | 20 a page per search | 10 per search | `max_pages` up to 50 |
| json-api | offset, page number or cursor; up to 5 MiB a response, 180 s in all | 100 | `pages.max` lowers it |
| html-list | page parameter or URL template, up to 5 URLs and 1000 cards a page; 5 MiB, 180 s | 100 per URL | `pages.max` lowers it |
| rss | page parameter; a feed without one lists only what its site puts in it, which the scanner cannot see | 100, 2000 items a page | `pages.max` lowers it |
| yc-jobs | the listing pages named in the entry (12 at most); a page shows 50 postings and has no next one | 12 | `yc_jobs.pages` |
| hn-whoishiring | the newest monthly threads | 2 threads, 2000 comments each | `threads` up to 3 |

A response size without a note here is limited to 2 MiB. `max_pages` in a scan request is for a quick probe of a new
source (at most 10); a normal scan leaves it out. A probe's own page limit is not always reported as a short read.

Postings older than `since_days` (10 for a normal run) are counted in `postings_found` but not sent. Undated ones are sent.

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
