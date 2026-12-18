# jhp.pipeline and jhp.worker (WP6)

The single-process worker that replaced the old desktop cron: schedule loop, resumable pipeline, task queue,
SSE bus and the run endpoints.

| Piece | Where |
|---|---|
| Slot math (DST-safe, `zoneinfo`) | `pipeline/slots.py` |
| Runs, run_steps (idempotency ledger), schedule | `pipeline/store.py` |
| Pipeline steps | `pipeline/runner.py` -> `discover.py`, `scoring_stage.py`, `prepare_stage.py` |
| Launch pack (prepare only) | `pipeline/launch_pack.py`, `pipeline/templates/launch.html` |
| Scanner client and scan stage | `pipeline/scanner_http.py`, `pipeline/scan_stage.py` |
| Events (worker writes `event_log`, api tails it) | `pipeline/events.py`, `api/routers/events.py` |
| Scheduler, task queue, handler registry, service, main | `worker/scheduler.py`, `loop.py`, `registry.py`, `service.py`, `main.py` |
| Maintenance (prune, VACUUM INTO backups) | `worker/maintenance.py` |

Pipeline steps, in order: `read_user_edits`, `scan`, `alerts`, `ingest`, `liveness_sweep`, `triage`, `evaluate`,
`select_top`, then per job `prepare_folder`, `tailor_cv`, `answers`, `apollo_contacts`, `outreach`, `finalize_job`,
then `export`. Each is a `run_steps` row keyed `(run_id, name, job_id)`; a finished step is never re-run, so a
resumed run never double-spends. Nothing applies, sends, connects or submits: the pack only opens links.

Adding a task handler: drop a module in `worker/handlers/` that exposes `HANDLERS = {TaskKind.X: fn}`; `fn` is sync or
async and takes `(ctx, payload)` or `(payload)` and returns a small dict or None (see `worker/registry.py`).

Run the tests (from `backend/`): `python -m pytest tests/pipeline -q -p no:cacheprovider`.
