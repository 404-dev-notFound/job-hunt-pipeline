# jhp.pipeline and jhp.worker (WP6)

The single-process worker that replaced the old desktop cron: schedule loop, resumable pipeline, task queue,
SSE bus and the run endpoints.

| Piece | Where |
|---|---|
| Slot math (DST-safe, `zoneinfo`) | `pipeline/slots.py` |
| Runs, run_steps (idempotency ledger), schedule | `pipeline/store.py` |
| What the Activity page shows of a run (reads only), and its wording | `pipeline/activity.py`, `pipeline/activity_text.py` |
| Pipeline steps | `pipeline/runner.py` -> `discover.py`, `describe_stage.py`, `scoring_stage.py`, `prepare_stage.py` |
| Launch pack (prepare only) | `pipeline/launch_pack.py`, `pipeline/templates/launch.html` |
| Scanner client and scan stage | `pipeline/scanner_http.py`, `pipeline/scan_stage.py` |
| Events (worker writes `event_log`, api tails it) | `pipeline/events.py`, `api/routers/events.py` |
| Scheduler, task queue, handler registry, service, main | `worker/scheduler.py`, `loop.py`, `registry.py`, `service.py`, `main.py` |
| Maintenance (prune, VACUUM INTO backups) | `worker/maintenance.py` |

Pipeline steps, in order: `read_user_edits`, `scan`, `alerts`, `ingest`, `refilter`, `liveness_sweep`, `describe`, `triage`, `evaluate`,
`select_top`, then per job `prepare_folder`, `tailor_cv`, `answers`, `apollo_contacts`, `outreach`, `finalize_job`,
then `export`. Each is a `run_steps` row keyed `(run_id, name, job_id)`; a finished step is never re-run, so a
resumed run never double-spends. Nothing applies, sends, connects or submits: the pack only opens links.

`refilter` (`pipeline/refilter.py`) applies the current profile to stored postings that have no job, once after each change of a
profile field the filters read. Without it a posting rejected under an old profile would never be looked at again, because the
scan skips known URLs. Existing jobs are never re-judged: a new exclude word only affects postings without a job. An empty title
list accepts everything, so nothing is re-filtered then. By hand: `python -m jhp.pipeline.refilter`.

`describe` reads the text of postings that were listed without one (through the scanner; at most 15 pages per host and 60 per
run). A job without at least 300 characters of description is never evaluated: it stays `Needs scoring` and its summary starts
with `Needs description:` and the reason. Its `describe` rows are the retry counter (5 attempts, growing waits).

Adding a task handler: drop a module in `worker/handlers/` that exposes `HANDLERS = {TaskKind.X: fn}`; `fn` is sync or
async and takes `(ctx, payload)` or `(payload)` and returns a small dict or None (see `worker/registry.py`).

Run the tests (from `backend/`): `python -m pytest tests/pipeline -q -p no:cacheprovider`.
