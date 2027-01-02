"""The words of the Activity page: stage names, what happened, why. Pure functions over counts and codes.

Everything here is built from numbers and our own codes, so no posting, CV or key text can reach these sentences.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from contracts.api_models import RunRejectReason
from contracts.models import Run


@dataclass(frozen=True)
class StageDef:
    name: str
    label: str
    steps: tuple[str, ...]  # run_steps names that belong to it


STAGES: tuple[StageDef, ...] = (
    StageDef("scan", "Read job sources", ("scan",)),
    StageDef("alerts", "Check job alerts", ("alerts",)),
    StageDef("ingest", "Filter new postings", ("ingest",)),
    StageDef("refilter", "Re-check older postings after a profile change", ("refilter",)),
    StageDef("liveness_sweep", "Check that jobs are still online", ("liveness_sweep",)),
    StageDef("describe", "Get full job descriptions", ("describe_plan", "describe")),
    StageDef("triage", "Quick AI screening", ("triage_plan", "triage")),
    StageDef("evaluate", "Detailed AI scoring", ("evaluate_plan", "evaluate")),
    StageDef("select_top", "Pick the best matches", ("select_top",)),
    StageDef("prepare", "Prepare CVs and drafts",
             ("prepare_folder", "tailor_cv", "answers", "apollo_contacts", "outreach", "finalize_job")),
    StageDef("export", "Update the export file", ("export",)),
)
HIDDEN_STEPS = frozenset({"run", "read_user_edits"})  # bookkeeping: nothing happens there that a person could act on

REASON_LABELS: dict[str, str] = {
    "skipped_title": "Job title",
    "skipped_location": "Location",
    "skipped_location_region": "Remote, but not from your region",
    "skipped_age": "Too old",
    "skipped_expired": "Application date has passed",
    "skipped_workplace": "Work mode (remote, hybrid, on site)",
    "skipped_salary": "Salary below your minimum",
    "skipped_visa": "No visa sponsorship",
    "skipped_excluded_company": "Company you excluded",
    "skipped_cooldown": "Applied there recently",
    "invalid_url": "Unusable link",
    "invalid_payload": "Unreadable posting",
    "css_over_limit": "Unreadable posting page",
    "internal_error": "Error in this app",
    "unknown job": "Error in this app",
}

MESSAGES: dict[str, str] = {
    "not_configured": "Not set up, so there was nothing to do.",
    "dry_run": "Skipped: a dry run writes no files.",
    "profile_unchanged": "Your profile has not changed since the last check.",
    "profile_no_titles": "Your profile has no job titles yet.",
    "profile_busy": "Another check is running. The next run does this.",
    "prepare_cap_zero": "Preparing documents is switched off (the limit is 0).",
    "user_owned": "You had already moved this job yourself.",
    "ScannerError": "The scanner service could not be reached. Check that all containers are running.",
    "scanner_unreachable": "The scanner service could not be reached. Check that all containers are running.",
    "invalid_key": "The AI provider refused your key. Check it in Settings, AI.",
    "no_credit": "Your AI provider account has no credit left.",
    "budget_stopped": "Your AI spending limit was reached.",
    "quota_exhausted": "The AI provider's daily limit is used up. The next run continues.",
    "rate_limited": "The AI provider asked us to slow down. The next run tries again.",
    "overloaded": "The AI provider was overloaded. The next run tries again.",
    "timeout": "The AI provider took too long to answer.",
    "network": "The AI provider could not be reached.",
    "bad_output": "The AI answer could not be used.",
    "provider_rejected": "The AI provider refused the request. This is a bug in this app, not in your jobs.",
    "attempts_exhausted": "Gave up after several attempts.",
    "interrupted": "Interrupted before it finished. The computer or the app was probably stopped.",
}
TOP_REASONS = 3


def plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def reason_label(code: str) -> str:
    return REASON_LABELS.get(code, code.removeprefix("skipped_").replace("_", " ").capitalize()[:80] or "Other")


def message_for(code: str | None, failed: bool) -> str | None:
    if not code:
        return None
    if code in MESSAGES:
        return MESSAGES[code]
    return "Stopped by an unexpected error." if failed else None


def stage_result(name: str, counts: Mapping[str, int]) -> str | None:
    """What a finished stage produced."""
    n = counts.get
    if name == "scan" and "scanned" in counts:
        days = n("lookback_days", 0)
        window = f" Lookback of {days} days, including undated postings." if days else ""
        return f"Read {plural(n('scanned', 0), 'posting')}." + window
    if name == "ingest" and "rejected" in counts:
        return f"{plural(n('new', 0), 'new job')}, {n('rejected', 0):,} filtered out."
    if name == "refilter" and "refiltered" in counts:
        return f"Checked {plural(n('refiltered', 0), 'older posting')}: {n('refilter_new', 0):,} now match."
    if name == "alerts" and "alerts" in counts:
        result = f"{plural(n('alerts', 0), 'posting')} from alerts."
        if n("gmail_failed"):
            return result + " Gmail check failed. Check the connection in Settings."
        if "gmail_checked" in counts:
            result += (f" Gmail checked {n('gmail_checked')} messages, {n('gmail_matches')} sender matches, "
                       f"{n('gmail_untrusted')} untrusted, {n('gmail_unsupported')} unsupported templates, "
                       f"{n('gmail_unmatched')} without recognized links, {n('gmail_postings')} postings received.")
            if n("gmail_waiting") or n("gmail_skipped"):
                result += f" {n('gmail_waiting')} pending, {n('gmail_skipped')} skipped."
        return result
    if name == "select_top" and "qualified" in counts:
        return f"{plural(n('qualified', 0), 'job')} chosen."
    return None


@dataclass(frozen=True)
class ScanTotals:
    """scan_cycles of the run's latest scan."""

    sources_total: int
    sources_ok: int
    sources_failed: int
    postings_new: int


def _scan_sentences(counts: Mapping[str, int], scan: ScanTotals | None) -> list[str]:
    if scan is None:
        return ["No job source was read."]
    failed = f" ({scan.sources_failed:,} could not be read)" if scan.sources_failed else ""
    sentences = [f"Read {plural(counts.get('scanned', 0), 'posting')} from {plural(scan.sources_ok, 'source')}{failed}."]
    if counts.get("scanned"):
        sentences.append(f"{scan.postings_new:,} had not been seen before." if scan.postings_new
                         else "All of them had been seen in earlier scans.")
    return sentences


def _outcome_sentences(counts: Mapping[str, int], reasons: Sequence[RunRejectReason]) -> list[str]:
    new, rejected = counts.get("new", 0), counts.get("rejected", 0)
    sentences = [f"{new:,} became {'a new job' if new == 1 else 'new jobs'}." if new else "No new jobs were added."]
    if rejected:
        sentences.append(f"{rejected:,} {'was' if rejected == 1 else 'were'} filtered out by your profile.")
    if reasons:
        sentences.append("Top reasons: " + ", ".join(f"{r.label.lower()} {r.count:,}" for r in reasons[:TOP_REASONS]) + ".")
    if counts.get("prepared"):
        sentences.append(f"Documents were prepared for {plural(counts['prepared'], 'job')}.")
    return sentences


def summarize(run: Run, scan: ScanTotals | None, reasons: Sequence[RunRejectReason] = (), stage: str | None = None) -> str:
    """The run in a few plain sentences."""
    if run.status == "queued":
        return "Waiting to start. The worker usually picks it up within a few seconds."
    if run.status == "running":
        return f"Running now: {stage[0].lower()}{stage[1:]}." if stage else "Running now."
    if run.status == "skipped_missed":
        return "This scheduled run did not happen, because the computer or the app was not running at that time."
    sentences = ["Dry run: no documents were written."] if run.dry_run else []
    if run.status == "cancelled":
        sentences.append("The run was cancelled.")
    if run.status == "budget_stopped":
        sentences.append("Stopped early: your AI spending limit was reached.")
    return " ".join([*sentences, *_scan_sentences(run.counts, scan), *_outcome_sentences(run.counts, reasons)])[:1000]
