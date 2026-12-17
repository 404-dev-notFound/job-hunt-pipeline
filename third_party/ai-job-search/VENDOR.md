# ai-job-search (vendored in part)

Upstream: ai-job-search, MIT licence, copyright (c) 2026 Mads Lorentzen (see `LICENSE`). Pristine pin: `d554e79`.

Ported to Python modules under `backend/jhp/` (each file header says "Derived from ai-job-search"):

| Upstream | Port |
|---|---|
| `tools/posting_guard.py`, `tests/test_posting_guard.py` | `backend/jhp/security/posting_guard.py`, `backend/tests/security/test_posting_guard.py` |
| `tools/job_key.py`, `tests/test_job_key.py` | `backend/jhp/domain/job_key.py`, `backend/tests/domain/test_job_key.py` |
| `tools/rank_state.py` (score maths, unreachable retry rule) | `backend/jhp/scoring/weights.py`, `backend/jhp/scoring/rank_state.py` |
| `04-job-evaluation.md` (eligibility, language, location gates) | `backend/jhp/scoring/gates.py` |

Changes: function API instead of CLIs, no `page_decode` or `seen_jobs.json` handling, tag scanning bounded and fail-closed
(`MAX_TAG_ATTR_CHARS`, `MAX_DEPTH`), invisible characters written as escapes in the source.
Also derived (career-ops, MIT, Santiago Fernandez de Valderrama, pin `f71ce045`): `url_key.py`, `trust.py`, `filters.py`,
`dedup.py` (repost rule), `bands.py`, `triage.py`; the licence copy for those lives with WP2 in `third_party/career-ops/`.
