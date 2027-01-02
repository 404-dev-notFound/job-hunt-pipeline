// Plain words for run, stage and source states. The API sends codes; the sentences of a run itself come from the API.
import type { RunDetail, RunSourceResult, RunStage, RunSummary } from "@/api/generated/types";
import type { BadgeTone } from "@/components/ui/misc";

type Word = { text: string; tone: BadgeTone };

export const RUN_STATUS: Record<RunSummary["status"], Word> = {
  queued: { text: "Queued", tone: "accent" },
  running: { text: "Running", tone: "accent" },
  succeeded: { text: "Done", tone: "success" },
  partial: { text: "Done, with problems", tone: "warning" },
  failed: { text: "Failed", tone: "danger" },
  budget_stopped: { text: "Stopped at spending limit", tone: "warning" },
  skipped_missed: { text: "Missed", tone: "neutral" },
  cancelled: { text: "Cancelled", tone: "neutral" },
};

export const STAGE_STATUS: Record<RunStage["status"], Word> = {
  pending: { text: "Waiting", tone: "neutral" },
  running: { text: "Running", tone: "accent" },
  succeeded: { text: "Done", tone: "success" },
  partial: { text: "Partly done", tone: "warning" },
  failed: { text: "Failed", tone: "danger" },
  skipped: { text: "Skipped", tone: "neutral" },
  budget_stopped: { text: "Stopped at spending limit", tone: "warning" },
};

export const TRIGGER: Record<RunSummary["trigger"], string> = { schedule: "Schedule", manual: "Started by you", onboarding: "Setup" };

export type SourceGroup = "failed" | "truncated" | "empty" | "ok";
export const SOURCE_GROUPS: Array<{ key: SourceGroup; label: string; tone: BadgeTone }> = [
  { key: "failed", label: "Not read", tone: "danger" },
  { key: "truncated", label: "Partly read", tone: "warning" },
  { key: "empty", label: "Empty", tone: "neutral" },
  { key: "ok", label: "Read", tone: "success" },
];

export function groupOf(source: RunSourceResult): SourceGroup {
  if (source.status === "partial") return "truncated";
  if (source.status === "reachable") return source.truncated ? "truncated" : "ok";
  return source.status === "empty" || source.status === "unverified_zero" ? "empty" : "failed";
}

const SOURCE_TEXT: Record<RunSourceResult["status"], string> = {
  reachable: "",
  empty: "The site answered, but lists no postings.",
  unverified_zero: "The site answered with no postings. That may be wrong.",
  partial: "The board lists more postings than were read.",
  slug_gone: "The careers page was not found. It may have moved.",
  network: "Could not connect to the site.",
  auth: "The site asks for a login.",
  server: "The site had an error.",
  blocked: "The site refused the request.",
  robots_disallowed: "The site's robots.txt does not allow scanning. Open it yourself.",
  timeout: "The site took too long to answer.",
  rate_limited: "The site asked us to slow down. The next run tries again.",
  not_reached: "The scan ended before this source was read.",
};

/** `truncation_reason` codes: the table in scanner/README.md. */
const SHORT_READ: Record<string, string> = {
  "request-budget": "Stopped at the request limit for one source.",
  "host-budget": "Stopped at the request limit for this site.",
  "run-budget": "The scan reached its time or request limit.",
  "time-budget": "Stopped at the time limit for one source.",
  "posting-cap": "Stopped at the posting limit.",
  "page-cap": "Stopped at the page limit.",
  "response-too-large": "The answer was too large to read.",
  "rate-limited": "The site asked us to slow down.",
  "fetch-error": "A later page could not be loaded.",
  "recent-window": "Stopped after reaching older listings on a newest-first board.",
  "page-repeat": "The site sent the same page again.",
};

/** What happened to one source, in a sentence or two. Empty when everything went well. */
export function sourceNote(source: RunSourceResult): string {
  const reason = source.truncation_reason ? SHORT_READ[source.truncation_reason] : undefined;
  if (source.error_code === "invalid_config") return "This source needs a corrected listing address or page selector.";
  if (source.error_code === "redirect_refused") return "The listing address redirected. Check the official careers page.";
  if (source.status === "network" && source.error_code === "robots_disallow") return "The scanner could not read robots.txt. Listings were skipped.";
  if (source.status === "blocked" && reason) return reason; // our own limit, not a refusal by the site
  if (source.status === "reachable" && source.postings_recent === 0) return "No postings fell within this run's lookback window.";
  return [SOURCE_TEXT[source.status], reason].filter(Boolean).join(" ");
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "";
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes} min ${seconds % 60} s` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** The run's progress in one phrase, for the live view. */
export function liveStep(run: RunDetail): string {
  if (run.status === "queued") return "Waiting to start";
  const stage = run.stages?.find((s) => s.status === "running");
  return stage ? stage.label : "Between two stages";
}
