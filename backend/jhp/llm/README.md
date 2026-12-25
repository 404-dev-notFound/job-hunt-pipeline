# jhp.llm: AI provider layer (WP4)

Router, budget guard, adapters (Anthropic, Gemini, Ollama), prompt library, key test.

- `router.Router` implements `LLMRouter`: tier -> model, circuit-breaker gate, `llm_cache`, spend caps, `ai_usage` ledger.
- `providers/{anthropic,gemini,ollama}.py` implement `LLMProvider`: tool-less, schema-constrained, retries with backoff,
  repair once, fail closed with `LLMError(bad_output)`. Keys are read through the `SecretStore` for the duration of one call.
- Time: all attempts of one call share the request's `timeout_s`; the call and its repair together stay under 280 s.
- `catalog.json` `overload_fallback` names a model of the SAME provider that takes over while the tier's model is overloaded
  (Gemini only). Each attempt then gets half of the time limit, 60 s at most. The log says `llm fallback`, the ledger names the model.
- Gemini uses `gemini-3.1-flash-lite` for every tier. `gemini-3.8-flash` is opt-in: set `ai.models.score` and `ai.models.tailor` with
  `PUT /api/settings` (there is no switch in the web app). It was overloaded in most of our calls in December 2026.
- Gemini gets schemas without array, length and pattern limits (it answers 400 "too many states" otherwise); `parse_output` enforces them.
- `prompts/*.j2` are versioned (`{# prompt_version: name-vN #}`); every prompt includes `_untrusted.j2`. Posting text always
  travels in `LLMRequest.untrusted_text` and is wrapped in `<untrusted_posting>` in the user turn only.
- `catalog.json` is the price table (versioned, labelled "estimate"). Unknown models are priced at the provider maximum.
- `keytest.py` + `worker/handlers/ai.py`: the `test_ai_key` task (one tiny call, status through `SecretStore.set_status`,
  3-posting model gate that falls back to the SCORE-tier model for triage).
- `recorded.py` + `backend/evals/golden.py`: offline replay of recorded outputs through the real validation path.

## Run the tests (no network, no key)

    cd backend
    python -m pytest tests/llm -q -p no:cacheprovider
    python -m evals.golden                      # prints the schema-valid rate
    python ../scripts/check_prompt_coverage.py  # every prompt has a versioned template with the untrusted block

Optional live smoke test (a few tenths of a cent): `JHP_LLM_LIVE=1 JHP_LIVE_TEST_ANTHROPIC_KEY=... pytest tests/llm/test_live_smoke.py`.
