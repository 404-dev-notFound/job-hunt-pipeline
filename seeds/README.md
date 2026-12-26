# Seeds

Versioned source lists that the app imports into its `sources` table.

```
seeds/uae/2026-12-26/uae-employers.yml   UAE employers and careers pages (241 entries, 17 recruiters)
seeds/uae/2026-12-26/recruiters.yml      UAE recruitment agencies (research companion, merged by seed id)
seeds/uae/2026-12-26/sources.json        generated rows for the `sources` table (do not edit)
```

The folder date is the seed version, so re-imports stay idempotent (`seed_id` is the slug of the
company name). Every board the research found is kept; boards that cannot be read safely
(login or CAPTCHA walls, unknown ATS, providers the scanner does not ship) are imported disabled
with a reason.

`status_reason` on an entry keeps it off and says why (contract `SourceReason`; the app shows it next to the careers page):

| Code | Meaning |
|---|---|
| `robots_disallowed` | robots.txt closes the listing or the only address it can be read from, or is refused or unreadable |
| `bot_protection` | the site answers scripts with a challenge or a block page |
| `login_required` | postings only after a login |
| `js_rendered` | the browser fills the list in; the page itself holds no postings |
| `no_adapter` | a job system the scanner cannot read yet |
| `no_job_list` | the careers page lists no postings (a form, an address, a general text) |
| `page_gone`, `site_unreachable` | the board or page is gone; the host did not answer |
| `stale_listings` | the listed postings are years or many months old |
| `no_local_openings`, `board_too_large` | not used by the current seed |

A correction to an entry (another provider or address) starts the source afresh on existing installations, unless the user
changed that source.

Tooling lives in `scanner/tools/seeds.mjs` (needs `npm ci` in `scanner/`):

```
node tools/seeds.mjs validate ../seeds/uae/2026-12-26/uae-employers.yml ../seeds/uae/2026-12-26/recruiters.yml
node tools/seeds.mjs build ../seeds/uae/2026-12-26 > ../seeds/uae/2026-12-26/sources.json
node tools/seeds.mjs check ../seeds/uae/2026-12-26          # fails when sources.json is stale
```

Rules for everything under `seeds/`:

- YAML (plus the generated `sources.json`). No spreadsheets, databases or PDFs (the repo guard rejects `.xlsx`, `.db`, `.sqlite`, `.pdf`).
- No directory named `data` anywhere in the repository (the repo guard rejects it).
- Public employer information only: company names, careers URLs, ATS identifiers. No people: the validator rejects email addresses, phone numbers, personal profile links and machine paths.
