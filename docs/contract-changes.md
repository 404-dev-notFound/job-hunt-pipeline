# Contract changes after the Wave 1 freeze

Each row is one change to `backend/contracts/` (or to what it governs), the migration or test that pins it, and the
package that has to adapt. Packages whose PR is still open: WP2 scanner, WP3 ingest and scoring, WP5 CV, WP9 backend
(sources). WP11 wires everything. Packages already on main were adapted in the same PR where a test forced it.

| # | Change | Pinned by | Who adapts |
|---|---|---|---|
| 1 | `ParsedFact.data` is `list[FactDatum{key, value}]` (unique keys) and `ProposedTemplate.rubric_weights` is `list[RubricWeight{key, value}] \| null` (unique dimension ids, weight >= 0 and finite). Free-form dicts became objects with empty `properties` under Anthropic structured outputs, so the model could only answer `{}`. Convert with `llm_outputs.fact_data_to_dict / fact_data_from_dict` and `rubric_weights_to_dict / rubric_weights_from_dict`. | `tests/contracts/test_models.py`, `tests/llm/test_schema_limits.py` (no schema may contain an empty object any more); golden `parse_cv` recordings | **WP5** (on main): `build_cards` now converts with `fact_data_to_dict` and its tests feed pairs (done in this PR). **WP8**: `propose_template` already ignores `rubric_weights`; if it starts using it, use `rubric_weights_to_dict`. The `parse_cv` prompt text still says "data holds short snake_case keys": WP4 may reword it to "a list of key/value pairs". |
| 2 | `Evaluation.dimensions` has exactly five entries, one per `DimensionId` (min and max length 5, unique ids). | `test_evaluation_dimensions_are_exactly_the_five_rubric_dimensions`; golden `evaluate` recordings carry five | Done in this PR: `evaluate-v2` asks for exactly five dimensions with at least one verbatim quote each; the scorer keeps its duplicate/missing guards as defence in depth (its tests build such lists around the contract). |
| 3 | `gmail:oauth_pending` is a stored secret name (PKCE verifier and one-time OAuth code). It is **internal**: `SecretName` (API path, `SecretInfo`) stays the six user names; new `InternalSecretName`, `StoredSecretName`, `USER_SECRET_NAMES`, `INTERNAL_SECRET_NAMES`; `SecretStore.put/get/delete/set_status` take `StoredSecretName`. `DbSecretStore.list_info` lists user names only. | `test_secret_names_registry`, `test_internal_oauth_pending_secret_is_stored_encrypted_but_never_listed` | **WP9** (on main): already uses it; `test_real_stack.py` keeps its fail-closed 409 test with a deliberately unknown name and adds a positive `/start` test against the real store. |
| 3b | AI provider id `claude_cli` (`AiSettingsUpdate.provider`) and the user-facing secret `claude_bridge_token` (write-only, `last4` only) for the Claude CLI bridge. | `test_claude_cli_is_a_known_ai_provider_with_its_own_token_secret` | **WP12** implements the provider (`jhp.llm.factory.PROVIDER_IDS`, key test, wizard check: `ai:claude_cli` is not a secret name, use `claude_bridge_token`). |
| 4 | `ingest_tokens` gets `client` (`extension` or `contrib`), `expires_at` and `CHECK(scope='ingest')` (migration 0002 rebuilds the table and backfills both columns from the stopgap `ingest_token_meta` row). The new columns are **nullable**: a row with `client IS NULL` is a legacy token and is unusable. Migration 0005 moves what the stopgap row still held into the table and deletes the row. | `tests/db/test_contract_followup_migrations.py`; `test_head_equals_schema_sql` | Done: WP9 writes and reads both columns, the `ingest_token_meta` row and the fallback are gone. A later migration can make `client` NOT NULL. |
| 5a | `POST /api/session` (body `SessionLogin{token}`, 204 + `jhp_access` cookie HttpOnly, SameSite=Strict, Path=/; 401) and `DELETE /api/session`. Security schemes `AccessToken` (header `X-Access-Token`), `AccessCookie` (cookie `jhp_access`) and `IngestBearer`; every operation lists its requirement (`/healthz`, `POST /api/session` and the Gmail callback are open; `/api/ingest/v1/*` take the bearer token). | `test_session_endpoints_are_documented`, `test_security_schemes_and_per_operation_requirements` | Already implemented by WP1. **WP7** frontend can drop its hand-written session call types. |
| 5b | `GET /api/jobs/{id}/evaluation` is implemented (WP3 router, returns the verified `Evaluation` stored in `job_scores.evaluation`; 404 when none; every text field is UNTRUSTED posting-derived data: **WP7** must render it as plain text). New endpoints, **contract only** (`planned` in `endpoints.py`, `[planned]` in `openapi-endpoints.md`, `x-planned: true` in `openapi.json`): `GET /api/jobs/{id}/contacts` (WP1), `GET` and `PUT /api/cv/decisions` (WP5), `GET /api/ingest/v1/status` (WP9), `POST /api/apollo/search` and `/reveal` (WP9). A planned row is skipped by its owner's conformance test; remove the flag in the PR that implements it. | `test_planned_endpoints_are_exactly_the_contract_only_ones_and_flagged_in_openapi` | **WP1** `contacts` GET; **WP5** decisions; **WP9** status + Apollo. Apollo `reveal` requires `confirm` to be the boolean `true`, spends a credit, and must never be called from the pipeline. `GET /api/ingest/v1/status` returns `{client, tiers, accepting}` and is authenticated by the ingest bearer token through an EXACT-path rule in the guard (WP1 guard + WP9), not by the `/api/ingest/v1/` prefix; the contrib CLI must stop when `accepting` is false, before any LinkedIn request. |
| 5c | `cv_decisions(job_id, slot_id, decision accepted\|dismissed, decided_at)`, owner WP5, `ON DELETE CASCADE` (migration 0003). `PUT /api/cv/decisions` replaces all decisions of one job. | `tests/db/test_contract_followup_migrations.py` | **WP5** implements the routes; **WP7** replaces its `localStorage` marks (`jhp.cv-decisions`) with the API. |
| 5d | `job_scores.evaluation` (nullable JSON, migration 0004) holds the verified `Evaluation` of an `evaluate` row; it is what `GET /api/jobs/{id}/evaluation` returns. | `test_job_scores_evaluation_holds_the_contract_evaluation_json_only_when_valid` | Done in this PR: WP3 stores the code-verified `Evaluation` (verified quotes only, code-computed levels and caps, prose stripped of links) and serves it. |
| 5e | `Task.result` of a succeeded `export` task is `ExportResult{document_id, file_name?, rows?, files_included?, files_skipped?}`; only `document_id` is guaranteed (`x-task-results` in `openapi.json`). | `test_export_result_shape_is_published_and_task_results_are_mapped` | **WP1**: nothing, the handler already returns exactly this; **WP7** reads `result.document_id`. |
| 5f | `GET /api/jobs/{id}/scores` returns `list[JobScore]` instead of `list[ScoreRecord]`. `JobScore` mirrors `job_scores` without `input_hash`, `run_step_id` and `evaluation`. The generated frontend client was regenerated (`FitPanel` and the mock fixture now use `JobScore`). | `test_job_score_mirrors_the_job_scores_table_without_internal_columns` | Done in this PR: WP3's route returns `JobScore`, `JobScoreOut` is gone. |
| 6 | `JHP_EXTENSION_ID`: the contract default in `env.py` stays **empty** (fail closed) and `jhp/core/config.py` now agrees: UNSET and empty both refuse every extension origin, so running the api outside compose is fail-closed (it used to fall back to the shipped id when unset). `compose.yaml` supplies the shipped id with `${JHP_EXTENSION_ID-hogeicid...}` (no colon): UNSET gives the id, `JHP_EXTENSION_ID=` (empty) stays empty, which is the documented off switch. `env.md` documents all three cases. | `test_compose_defaults_jhp_extension_id_to_the_committed_extension_key`, `test_rendered_extension_id_is_the_shipped_id_when_unset_empty_when_empty_and_the_value_when_set` (real `docker compose config`), `tests/core/test_config.py` | Nobody. |
| 7a | `JobsRepo.find_by_url_keys(keys) -> {url_key: Job}` (at most 50 keys) and `jobs_for_company(company_key, limit=100) -> list[Job]` (newest first, any status, limit 1..200). Implemented in `SqlJobsRepo`. | `tests/db/test_jobs_repo.py` | WP3 keeps `SqlJobIndex` (matching also needs `role_key`, `city_key` and the posting's requisition id, which the contract `Job` does not carry); `tests/domain/test_job_index_parity.py` pins that both paths return the same jobs. |
| 7b | `JobsRepo.create_or_merge` into a job whose status is in `USER_OWNED` writes **only** new url keys and a `job_sources` row (no fills, no `possible_duplicate_of`); result `merged` when something was added, else `duplicate`. Implemented in `SqlJobsRepo`; its old test, which merged into an `Applied` job and expected fills, now uses a `Queued` one. | `test_merge_into_a_user_owned_job_writes_only_url_keys_and_a_source_row` | WP3 already sends no `JobUpsert` for a user-owned match (`test_user_owned_matches_never_reach_the_repo`). |
| 7c | `PromptRenderPort` (WP4 implements, others call): the renderer must escape the untrusted delimiter inside `untrusted_text` and tag each request with an id the text cannot know. Docstring only; `PromptLibrary.build_request` already does this. | `test_prompt_render_port_documents_that_the_untrusted_delimiter_must_be_escaped` | **WP3/WP5/WP8**: never write `system` text yourself and never remove WP4's escaping as redundant. |
| 8 | `sources.status_reason` and `sources.next_retry_at` (migration 0006); `SourceReason` (closed list); `Source.status_reason`, `Source.next_retry_at`, `SourceHealth.reason`, `SourceHealth.next_retry_at`. A source is switched off by the app exactly when `enabled = 0` and `fail_count >= 5`; `user_modified` now only means the user's own choice. | `tests/sources/test_store.py`, `test_recover.py`, `test_0006_adds_the_source_health_columns_keeps_the_rows_and_can_be_undone` | **WP7** shows the reason next to the careers page. |

## Conventions that were already decided (no contract change)

- **Task handlers** have the WP6 registry signature `(ctx, payload)` (`jhp.worker.registry`); raise `TaskFailed(code)` to
  fail a task. The old per-package `handle_x(payload)` shapes must be wrapped.
- **`BudgetPort`** is `jhp.pipeline.ports.BudgetPort` (WP6's view of WP4's spend guard: `check(run_id)`, `usage(run_id)`).
  The router's per-run cap is per router instance; WP11 builds one router per run.
- **Migrations**: `contracts/schema.sql` is the state at Alembic head, and revisions 0002 to 0007 change what 0001 created.
  A new table or column needs a schema.sql edit, a revision and an owner row in `contracts/tables.py`.

## URL contract (this PR, WP3 follow-up)

`HttpsUrl` now requires dot-separated host labels of 1..63 characters (no empty label, host at most 253), no userinfo
and a port of 1..65535. URLs such as `https://x..example/j`, `https://example.com:99999/j` or a 64-character label used
to pass the contract but produce an empty url key, so unrelated postings would share it. `SqlIngestService` also
refuses a posting whose page URL has no key (`rejected`, reason `invalid_url`) and drops an apply link without one.

## Scoring checked against the confirmed facts

- `Requirement.match` gains `unknown`, and `StrengthGap` gains `fact_ids` (default empty). A `yes` or `partial` counts
  only with the ids of confirmed facts.
- `GET /api/jobs/{id}/evaluation` returns `VerifiedEvaluation`: `Evaluation` plus the gates `experience` and `education`
  (decided in code), an optional `verification` block, and a `strengths` list that may be empty. The model still answers
  with `Evaluation`; rows stored before this change stay readable.
- `rubric_v2` marks rows scored under these rules. Jobs whose latest evaluation is older are evaluated once more.

## Reading whole boards (scanner)

- `ScanSource.max_pages` is optional and defaults to null: read the whole board. It used to default to 3, and most
  providers take a page limit as a quick probe, so every paged board was cut at three pages, mostly without a word. Only
  `detect_source` still sends a number.
- `SourceResultLine` gains `truncated` (bool), `truncation_reason` (string or null), `pages_read` and `postings_found`.
  All have defaults, so an older line still parses. `count` is unchanged: the postings sent, after the `since_days` filter.
  `postings_found` is what the board lists. The reasons are listed in `scanner/README.md`.
- `status` is `empty` only when the board lists nothing. A board with postings that are all older than `since_days` is now
  `reachable` with `count` 0.

## Sources: who switched it off, and where to look

`Source` gains two read-only fields with defaults: `auto_disabled` (the marker of row 8: off with five failures in a row, so
switched off by the app and not by the user) and `careers_url` (https only, or null). Both are worked out when a row is read; no column was added.

## Run activity

- New table `scan_source_results` (owner WP2, migration 0007): one row per source and scan, newest 50 scans kept.
- `source_result` lines may carry `error_code`, the cause of a failure (`ENOTFOUND`, `robots_disallow`). It is optional.
- `GET /api/runs` returns `RunSummary` (`Run` plus `duration_s` and `summary`) and `GET /api/runs/{id}` returns `RunDetail`
  (stages, sources, filter reasons, AI use). Every field of `Run` is still there. `POST /api/runs` still returns `Run`.
- New `GET /api/runs/{id}/network`: outside connections of a run, per host. `GET /api/network-log` takes `outside_runs`.
