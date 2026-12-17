# WP3: ingest safety, dedup, filters and the scoring engine

Packages: `jhp/security` (posting guard, ingest gate, trust), `jhp/domain` (keys, dedup, filters, ingest service,
inbox processor), `jhp/scoring` (weights, bands, gates, liveness retry, triage and evaluate, `SqlScorer`) and
`jhp/api/routers/scores.py` (`build_router`). No code here calls an LLM: `SqlScorer` receives an `LLMRouter`.

Run the tests from `backend/`:

    python -m pytest tests/security tests/domain tests/scoring -q -p no:cacheprovider
    python -m pytest -m "not slow" -q -p no:cacheprovider --cov --cov-fail-under=88

`tests/domain/fixtures/url_key_golden.json` holds 200 URLs with the output of the Node `url-key.mjs` (career-ops
f71ce045); the scanner's vendored copy must reproduce it too.
