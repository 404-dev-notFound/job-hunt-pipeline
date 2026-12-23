# WP3: ingest safety, dedup, filters and the scoring engine

Packages: `jhp/security` (posting guard, ingest gate, trust), `jhp/domain` (keys, dedup, filters, ingest service,
inbox processor), `jhp/scoring` (weights, bands, gates, liveness retry, triage and evaluate, `SqlScorer`) and
`jhp/api/routers/scores.py` (`build_router`). No code here calls an LLM: `SqlScorer` receives an `LLMRouter`.

Run the tests from `backend/`:

    python -m pytest tests/security tests/domain tests/scoring -q -p no:cacheprovider
    python -m pytest -m "not slow" -q -p no:cacheprovider --cov --cov-fail-under=88

`tests/domain/fixtures/url_key_golden.json` holds 200 URLs with the output of the Node `url-key.mjs` (upstream
f71ce045); the scanner's vendored copy must reproduce it too.

## Ported upstream code (for NOTICE / docs/ATTRIBUTION.md, owned by WP10)

* ai-job-search, MIT, Mads Lorentzen, pin `d554e79` (licence copy: `backend/jhp/security/LICENSE.ai-job-search`):
  `posting_guard.py`, `job_key.py`, the score maths and unreachable retry rule (`scoring/weights.py`,
  `scoring/rank_state.py`), the eligibility/language/location gates (`scoring/gates.py`) and their tests.
* The upstream scanner project, MIT, Santiago Fernandez de Valderrama, pin `f71ce045` (named in NOTICE by WP10;
  licence copy with WP2): `url_key.py`, `security/trust.py`, `filters.py`, `dedup.py` (repost rule), `scoring/bands.py`,
  `scoring/triage.py`. The Node `url-key.mjs` adds a query parameter for `#/job/<id>` fragments whose name carries the
  upstream product name; the Python port and the golden file use `_fragment_job_id`, and the scanner's vendored copy
  must rename it the same way.

## Requirement on WP4's `evaluate` prompt
Scores are only credited for dimensions whose evidence quote really occurs in the posting (or the profile brief for
`source: profile`). The evaluate prompt MUST ask the model for verbatim quotes for EVERY dimension (curly quotes, dashes and
`...` between fragments are tolerated; paraphrases are not). A dimension without a verified quote is capped at 60 and
compensation without one is dropped; see `backend/tests/scoring/test_calibration.py` for the resulting score distribution.
The per-request wrapper tag name that WP4 puts around posting text MUST contain `untrusted` (the text escaper neutralises
anything shaped like `<untrusted...>` / `</untrusted...>` / `<\/untrusted...>`).
The inbox keeps a consumer's claim as `claim:<iso time>` in `inbox.processed_at` until the row is finished.
