# Seeds

Versioned source lists that the app imports into its `sources` table.

Planned layout (plan A0, owned by WP2 from Wave 1):

```
seeds/uae/2026-12-08/uae-employers.yml   UAE employers and careers pages
seeds/uae/2026-12-08/recruiters.yml      UAE recruitment agencies
```

The UAE seed is relocated here by WP2, not by WP0. The source files are scanned
with the personal-data denylist before the commit that adds them, and the folder
date is the seed version, so re-imports stay idempotent.

Rules for everything under `seeds/`:

- YAML only. No spreadsheets, databases or PDFs (the repo guard rejects `.xlsx`, `.db`, `.sqlite`, `.pdf`).
- No directory named `data` anywhere in the repository (the repo guard rejects it).
- Public employer information only: company names, careers URLs, ATS identifiers. No people.
