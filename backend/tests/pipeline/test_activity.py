"""The Activity page's reads over a real database: what a run did, in plain words, live and afterwards."""
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import insert

from contracts import tables
from jhp.db.logs import NetworkLog
from jhp.pipeline.activity import RunActivity
from jhp.pipeline.activity_text import message_for, reason_label

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
START = "2026-12-26T09:00:00Z"


def add(engine, table, **values):
    with engine.begin() as conn:
        return conn.execute(insert(table).values(**values)).inserted_primary_key[0]


def add_run(engine, status="succeeded", counts=None, **over):
    row = dict(trigger="manual", status=status, started_at=START, finished_at="2026-12-26T09:10:00Z", counts=json.dumps(counts or {}), skipped="[]")
    row.update(over)
    return add(engine, tables.runs, **row)


def add_step(engine, run_id, name, status="succeeded", job_id="", start="09:03:00", end="09:04:00", **over):
    return add(engine, tables.run_steps, run_id=run_id, name=name, status=status, job_id=job_id, attempts=over.pop("attempts", 1),
               started_at=start and f"2026-12-26T{start}Z", finished_at=end and f"2026-12-26T{end}Z", **over)


def add_inbox(engine, at, status="rejected", reasons=()):
    result = json.dumps({"status": status, "job_id": None, "reasons": list(reasons)})
    add(engine, tables.inbox, origin="scanner", payload="{}", received_at=START, processed_at=at, result=result)


def add_cycle(engine, run_id, total=3, ok=2, failed=1, new=0):
    return add(engine, tables.scan_cycles, run_id=run_id, started_at=START, sources_total=total, sources_ok=ok,
               sources_failed=json.dumps([{"source_id": "9", "status": "network"}] * failed), postings_new=new)


def add_result(engine, cycle, run_id, source_id, name, status="reachable", **over):
    add(engine, tables.scan_source_results, scan_cycle_id=cycle, run_id=run_id, source_id=source_id, source_name=name, provider="lever",
        status=status, at="2026-12-26T09:01:00Z", **over)


@pytest.fixture
def activity(engine):
    return RunActivity(engine)


def stage(detail, name):
    return next(s for s in detail.stages if s.name == name)


def test_the_summary_says_why_a_run_found_nothing_new(engine, activity):
    run = add_run(engine, "partial", {"scanned": 3317, "new": 0, "rejected": 3})
    add_cycle(engine, run, total=130, ok=118, failed=12, new=103)
    add_step(engine, run, "ingest")
    add_inbox(engine, "2026-12-26T09:03:10.123456+00:00", reasons=["skipped_location", "skipped_title"])
    add_inbox(engine, "2026-12-26T09:03:11+00:00", reasons=["skipped_location"])
    add_inbox(engine, "2026-12-26T09:04:00.900000+00:00", reasons=["skipped_workplace"])  # the last second still counts
    add_inbox(engine, "2026-12-26T09:03:12+00:00", status="new")
    add_inbox(engine, "2026-12-26T08:00:00+00:00", reasons=["skipped_salary"])  # an earlier run
    add_inbox(engine, "2026-12-26T09:09:00+00:00", reasons=["skipped_salary"])  # pasted by the user later on
    add_inbox(engine, "claim:2026-12-26T09:03:12+00:00", reasons=[])
    detail = activity.detail(run, NOW)
    assert detail.filtered_out == 3
    assert [(r.code, r.label, r.count) for r in detail.reject_reasons][0] == ("skipped_location", "Location", 2)
    assert {r.code for r in detail.reject_reasons} == {"skipped_location", "skipped_title", "skipped_workplace"}
    assert detail.summary.startswith("Read 3,317 postings from 118 sources (12 could not be read). 103 had not been seen before. "
                                     "No new jobs were added. 3 were filtered out by your profile. Top reasons: location 2, ")
    assert detail.active is False and detail.duration_s == 600


def test_a_resumed_ingest_counts_from_the_start_of_the_run(engine, activity):
    run = add_run(engine)
    add_step(engine, run, "ingest", start="09:08:00", end="09:09:00", attempts=2)
    add_inbox(engine, "2026-12-26T09:02:00+00:00", reasons=["skipped_age"])
    assert activity.detail(run, NOW).filtered_out == 1


def test_the_list_has_duration_and_a_line_per_run(engine, activity):
    done = add_run(engine, counts={"scanned": 5, "new": 1, "prepared": 1})
    add_cycle(engine, done, ok=1, failed=0, new=1)
    add_run(engine, "skipped_missed", started_at=START, finished_at=START)
    live = add_run(engine, "running", finished_at=None)
    add_run(engine, "queued", started_at=None, finished_at=None)
    queued, running, missed, first = activity.list(20, 0, NOW)
    assert (queued.duration_s, running.duration_s, missed.duration_s, first.duration_s) == (None, 3600, 0, 600)
    assert queued.summary.startswith("Waiting to start") and running.id == live and running.summary == "Running now."
    assert "did not happen" in missed.summary
    assert first.summary == ("Read 5 postings from 1 source. 1 had not been seen before. 1 became a new job. "
                             "Documents were prepared for 1 job.")
    assert [r.id for r in activity.list(1, 1, NOW)] == [live]


@pytest.mark.parametrize(("over", "expected"), [
    ({"status": "budget_stopped"}, "Stopped early: your AI spending limit was reached. No job source was read."),
    ({"status": "cancelled"}, "The run was cancelled."),
    ({"dry_run": 1}, "Dry run: no documents were written."),
])
def test_the_summary_names_special_runs(engine, activity, over, expected):
    assert activity.detail(add_run(engine, **over), NOW).summary.startswith(expected)


def test_a_scan_that_only_saw_known_postings_says_so(engine, activity):
    run = add_run(engine, counts={"scanned": 7})
    add_cycle(engine, run, ok=1, failed=0)
    assert "All of them had been seen in earlier scans." in activity.detail(run, NOW).summary


def test_a_live_run_shows_its_stage_and_the_sources_read_so_far(engine, activity):
    run = add_run(engine, "running", finished_at=None)
    cycle = add_cycle(engine, run, total=130)
    add_step(engine, run, "read_user_edits", "skipped")
    add_step(engine, run, "scan", "running", start="09:59:00", end=None)
    add_result(engine, cycle, run, 7, "Beta", postings_found=4, postings_new=2, pages_read=1)
    add_result(engine, cycle, run, 8, "Alpha", "partial", truncated=1, truncation_reason="page-cap")
    detail = activity.detail(run, NOW)
    assert detail.active and detail.summary == "Running now: read job sources."
    assert [s.name for s in detail.stages][:2] == ["scan", "alerts"] and len(detail.stages) == 11
    assert (stage(detail, "scan").status, stage(detail, "scan").duration_s, stage(detail, "ingest").status) == ("running", 60, "pending")
    assert detail.sources_total == 130 and [s.name for s in detail.sources] == ["Alpha", "Beta"]
    assert detail.sources[0].truncated and detail.sources[0].truncation_reason == "page-cap"


def test_only_the_latest_scan_of_a_resumed_run_is_shown(engine, activity):
    run = add_run(engine)
    first, second = add_cycle(engine, run), add_cycle(engine, run, total=1)
    add_result(engine, first, run, 7, "Old")
    add_result(engine, second, run, 7, "New", "not_reached")
    detail = activity.detail(run, NOW)
    assert detail.sources_total == 1 and [(s.name, s.status) for s in detail.sources] == [("New", "not_reached")]


def test_stage_results_problems_and_job_progress(engine, activity):
    run = add_run(engine, "partial", {"scanned": 1, "new": 2, "rejected": 1, "refiltered": 1200, "refilter_new": 4, "alerts": 1, "qualified": 1})
    for name in ("scan", "ingest", "refilter", "alerts", "select_top", "triage_plan", "evaluate_plan"):
        add_step(engine, run, name)
    add_step(engine, run, "liveness_sweep", "skipped", error_code="not_configured")
    add_step(engine, run, "triage", job_id="J-0001")
    add_step(engine, run, "triage", "failed", job_id="J-0002", error_code="timeout", error_detail="ProviderError: slow")
    add_step(engine, run, "evaluate", "budget_stopped", job_id="J-0001", error_code="budget_stopped")
    add_step(engine, run, "tailor_cv", "running", job_id="J-0001", end=None)
    add_step(engine, run, "export", "failed", error_code="PermissionError")
    add_step(engine, run, "brand_new_step")
    detail = activity.detail(run, NOW)
    said = {s.name: s.message for s in detail.stages}
    assert said["scan"] == "Read 1 posting." and said["ingest"] == "2 new jobs, 1 filtered out."
    assert said["refilter"] == "Checked 1,200 older postings: 4 now match." and said["alerts"] == "1 posting from alerts."
    assert said["select_top"] == "1 job chosen." and said["liveness_sweep"].startswith("Not set up")
    assert stage(detail, "liveness_sweep").status == "skipped" and stage(detail, "liveness_sweep").error_code is None
    triage = stage(detail, "triage")
    assert (triage.status, triage.jobs_total, triage.jobs_done, triage.jobs_failed) == ("partial", 2, 2, 1)
    assert (triage.error_code, triage.error_detail, triage.message) == ("timeout", "ProviderError: slow", "The AI provider took too long to answer.")
    assert stage(detail, "evaluate").status == "budget_stopped"
    assert (stage(detail, "prepare").status, stage(detail, "prepare").error_code) == ("failed", "interrupted")
    assert (stage(detail, "export").status, said["export"]) == ("failed", "Stopped by an unexpected error.")
    assert detail.stages[-1].label == "Brand new step"
    assert "describe" not in said  # the run is over and never got there


def test_ai_use_is_added_up_per_model_and_counts_failed_calls(engine, activity):
    run, other = add_run(engine), add_run(engine)
    step = add_step(engine, run, "triage", job_id="J-0001")
    foreign = add_step(engine, other, "triage", job_id="J-0001")
    def use(step_id, model, tokens, usd):
        with engine.begin() as conn:
            conn.execute(insert(tables.ai_usage).values(ts=START, run_step_id=step_id, provider="gemini", model=model, tier="triage",
                                                        tokens_in=tokens, tokens_out=tokens, tokens_cached=0, est_cost_usd=usd))
    use(step, "example-model:attempt", 0, 0)
    use(step, "example-model:attempt", 0, 0)
    use(step, "example-model", 100, 0.5)
    use(foreign, "example-model", 999, 9)
    ai = activity.detail(run, NOW).ai
    assert (ai.calls, ai.tokens_in, ai.tokens_out, ai.est_cost_usd) == (2, 100, 100, 0.5)
    assert [(m.model, m.calls) for m in ai.models] == [("example-model", 2)]


def test_outside_connections_are_grouped_by_run_and_the_rest_stays_in_the_general_log(engine, activity):
    run = add_run(engine)
    waiting = add_run(engine, "queued", started_at=None, finished_at=None)
    log = NetworkLog(engine)

    def at(hour, minute, second=0):
        return datetime(2026, 12, 26, hour, minute, second, tzinfo=timezone.utc)

    for when, host, status in ((at(9, 0), "a.example.com", "200"), (at(9, 10), "a.example.com", "503"), (at(9, 5), "a.example.com", "404"),
                               (at(9, 6), "b.example.com", "network"), (at(9, 10, 1), "c.example.com", "200")):
        log.append(when, "scanner", host, "job_source", status, 10)
    hosts = activity.network(run, NOW)
    assert [(h.host, h.requests, h.failed, h.bytes) for h in hosts] == [("a.example.com", 3, 1, 30), ("b.example.com", 1, 1, 10)]
    assert hosts[0].last_at == at(9, 10)
    assert [e.host for e in log.list(outside_runs=True)] == ["c.example.com"] and len(log.list()) == 5
    assert activity.network(waiting, NOW) == [] and activity.network(999, NOW) is None


def test_unknown_codes_stay_readable():
    assert reason_label("skipped_new_rule") == "New rule" and reason_label("") == "Other"
    assert message_for("KeyError", failed=True) == "Stopped by an unexpected error."
    assert message_for("no_contacts_to_draft", failed=False) is None and message_for(None, failed=True) is None
