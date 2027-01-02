# Vendored code

Everything under `scanner/vendor/` is derived from career-ops (MIT, copyright (c) 2026 Santiago
Fernández de Valderrama; licence text in `LICENSE` next to this file, which ships in the scanner image). The robots.txt matcher inside
it was ported upstream from ai-job-search (MIT, copyright (c) 2026 Mads Lorentzen); that notice is kept
in `lib/robots-check.mjs`. Each file carries a one-line "Derived from ..." header.

Base: career-ops `f71ce045`. Files that exist only in the maintainer's working tree on top of that commit
(`_generic-source`, `_html-select`, `rss`, `json-api`, `html-list`, `hn-whoishiring`, `yc-jobs`,
`lib/remote-region`, and the Workday TLS 1.3 change) are included as they were at the time of the port.

## Files

| Path | Origin | Change |
|---|---|---|
| `providers/_registry.mjs` | upstream | none |
| `providers/_types.js` | upstream | none (documentation only) |
| `providers/_http.mjs` | upstream `_http.mjs` | rewritten shim: only retry/sleep helpers kept (verbatim); the transport, DNS guard, disk cache and proxy support were dropped in favour of `scanner/lib/transport.mjs`; browser-like User-Agents map to the honest scanner UA; policy refusals are never retried; a Retry-After beyond 32 s ends the retries (upstream: clamped) |
| `providers/_generic-source.mjs`, `_html-select.mjs`, `_html-entities.mjs`, `_html-entity-table.mjs`, `_html-to-text.mjs`, `_ids.mjs`, `_safe-url.mjs`, `_salary-text.mjs`, `_country.mjs`, `_config-utils.mjs`, `_workplace-type.mjs`, `_trust-validator.mjs` | upstream | suppression comments removed; `DESCRIPTION_CAP` raised from 4000 to 12000 (contract limit); `_html-select`: a quote opens an attribute value only after `=`; `_generic-source`: robots errors carry the gate's code |
| `providers/{greenhouse,lever,ashby,workable,smartrecruiters,teamtailor,recruitee,pinpoint,oraclecloud,successfactors,workday,phenom,avature,eightfold,radancy,amazon,google}.mjs` | upstream | `oraclecloud.mjs` checks date ordering before stopping at the lookback. `eightfold.mjs` identifies invalid host configuration. `successfactors.mjs`: reads the public `/search/` page (rows and tiles, `locationsearch`), tiles up to 24 KB, a robots.txt refusal of the JSON API is reported; `workday.mjs`: TLS 1.3-only is the default for every request (upstream: opt-in per entry), "30+ Days Ago" counts as older than a shorter scan window, `ctx.resolvePlaceholders: false` skips the per-posting location requests. All: a later page that fails keeps the earlier ones, every short read is tagged for `lib/board-truncation.mjs`, single requests are retried like paged ones, higher default page limits (table in `scanner/README.md`). `teamtailor.mjs` pages with `offset`; `lever.mjs` keeps at most 12 MiB of a sliced board |
| `providers/{rss,json-api,html-list,hn-whoishiring,yc-jobs}.mjs` | maintainer working tree | `ctx.maxPages` caps the pages of a probe and is absent in a normal scan; page cap 100, 180 s budget; `json-api` may send a `tz` header; `html-list` reports missing selectors, `json-api` checks `has_more` and detects repeated cursors. `json-api` can follow a cursor (`pages.next`) and offsets follow the rows received; `hn-whoishiring` carries the post text as description with emails and phone numbers removed |
| `lib/robots-check.mjs` | upstream `robots-check.mjs` | no default transport (the scanner injects its guarded one), product token is the scanner's, SSRF address check uses `lib/ip-guard.mjs` |
| `lib/liveness-core.mjs` | upstream `liveness-core.mjs` | only the pure `classifyLiveness` and `isClosureEvidence` are kept |
| `lib/url-key.mjs`, `lib/linkedin-url.mjs`, `lib/himalayas-posting.mjs` | upstream | no file or env access: the shared aggregator domain list is inlined; only the pure Himalayas URL resolver is kept; the fragment marker param is `_fragment_job_id` (was named after the upstream product). Pinned to the Python port (`backend/jhp/domain/url_key.py`) by `test/fixtures/url_key_golden.json` (200 URLs, copied from `backend/tests/domain/fixtures/`) |
| `lib/remote-region.mjs`, `lib/board-truncation.mjs`, `lib/ascii-fold.mjs`, `lib/ats-vendor.mjs` | upstream / working tree | none |

## Deliberately not vendored

Playwright and every browser path, `workatastartup` (login wall: never scraped), the other ~150 providers,
the on-disk HTTP cache, proxy support, the process-wide `dns.lookup` patch, and the tracker/scan-history
code. The scanner never opens a browser and never writes a file.

## Updating

Copy the new upstream file, re-apply the changes in the table, run `npm test` (the provider fixture tests
and `tools/lint.mjs` catch drift), and update the base commit above.
