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
