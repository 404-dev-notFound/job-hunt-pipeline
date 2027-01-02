import type { Source } from "@/api/generated/types";
import type { BadgeTone } from "@/components/ui/misc";
import { formatDateTime } from "@/lib/jobs";

export type SourceState = "working" | "empty" | "not_scanned" | "failing" | "turned_off" | "gone" | "robots" | "no_adapter" | "off";

/** Every state in the order the summary and the filter show them. `count` completes "12 ...". */
export const SOURCE_STATES: Record<SourceState, { label: string; count: string; tone: BadgeTone }> = {
  working: { label: "Working", count: "working", tone: "success" },
  empty: { label: "Returned no postings", count: "returned no postings", tone: "neutral" },
  not_scanned: { label: "Not scanned yet", count: "not scanned yet", tone: "neutral" },
  failing: { label: "Could not be read last time", count: "could not be read last time", tone: "warning" },
  turned_off: { label: "Turned off after repeated failures", count: "turned off after failures", tone: "warning" },
  gone: { label: "Board not found", count: "board not found", tone: "danger" },
  robots: { label: "Site blocks automated scanning", count: "blocked by the site's robots.txt", tone: "danger" },
  no_adapter: { label: "Cannot be scanned automatically", count: "cannot be scanned automatically", tone: "neutral" },
  off: { label: "Off", count: "switched off", tone: "neutral" },
};
export const STATE_ORDER = Object.keys(SOURCE_STATES) as SourceState[];

const HEALTHY = ["reachable", "partial", "empty", "unverified_zero"];
const REASONS: Partial<Record<NonNullable<Source["scrape_status"]>, string>> = {
  network: "The site could not be reached.",
  timeout: "The site took too long to answer.",
  server: "The site answered with an error.",
  auth: "The site asks for a login.",
  blocked: "The site refused the scan, or its answer was too large.",
  rate_limited: "The site asked the app to slow down.",
};

type Reason = NonNullable<Source["status_reason"]>;
/** Why the shipped list keeps a site off. */
const CANNOT_SCAN: Partial<Record<Reason, string>> = {
  js_rendered: "The site builds its job list with scripts, which the app does not run.",
  bot_protection: "The site turns automated visitors away.",
  login_required: "The site shows its jobs only after a login.",
  site_unreachable: "The site did not answer when the list was checked.",
  no_job_list: "The site has no public list of jobs.",
  no_adapter: "The app has no reader for this site.",
};
const LEFT_OFF: Partial<Record<Reason, string>> = {
  no_local_openings: "It had no openings in your region when the list was checked.",
  board_too_large: "Its job board is too large to read in one run.",
  stale_listings: "Its job list is out of date.",
};

/** The one state a person needs to know, worked out from the stored fields. The site's own limits come before on and off. */
export function sourceState(source: Source): SourceState {
  const status = source.scrape_status;
  const reason = source.status_reason;
  if (status === "robots_disallowed" || reason === "robots_disallowed") return "robots";
  if (status === "slug_gone" || reason === "page_gone") return "gone";
  if (!source.provider || (!source.enabled && reason && CANNOT_SCAN[reason])) return "no_adapter";
  if (source.auto_disabled) return "turned_off";
  if (!source.enabled) return "off";
  // No failure counted: a source that was just turned on again, or a note from the shipped list. The next run finds out.
  if (status && !HEALTHY.includes(status)) return source.fail_count || status === "rate_limited" ? "failing" : "not_scanned";
  // The shipped list carries the result of the check made when it was built. Only last_ok_at says this app read the site.
  if (!status || !source.last_ok_at) return "not_scanned";
  return status === "reachable" || status === "partial" ? "working" : "empty";
}

/** What the state means for the user, in one or two sentences; null when the label says it all. */
export function stateHint(source: Source, state: SourceState): string | null {
  const reason = (source.scrape_status && REASONS[source.scrape_status]) ?? "";
  const why = source.status_reason;
  const retry = formatDateTime(source.next_retry_at);
  switch (state) {
    case "working":
      if (why === "rate_limited") return "The site limited requests. Saved the available results and paused further checks.";
      if (source.scrape_status === "partial") return "The site lists more postings than the app reads in one run.";
      return why === "no_recent_postings" ? "It has openings, but none was posted recently." : null;
    case "empty": return "The site was read, but it lists nothing right now.";
    case "not_scanned": return "It is read in the next run.";
    case "failing": return `${reason} The app tries again ${retry ? `after ${retry}` : "in the next run"}.`.trim();
    case "turned_off": return `${reason} Turn it on again to retry.`.trim();
    case "gone": return `${source.auto_disabled ? "The app turned it off after several tries. " : ""}The employer may have moved its job board. Open the careers page to check.`;
    case "robots": return "Its robots.txt file does not allow it, and the app respects that. Open the careers page yourself.";
    case "no_adapter": return `${(why && (CANNOT_SCAN[why] ?? LEFT_OFF[why])) ?? CANNOT_SCAN.no_adapter} Open the careers page yourself.`;
    case "off": return (why && LEFT_OFF[why]) ?? null;
  }
}

/** A site the app has a reader for. */
export const canScan = (source: Source): boolean => Boolean(source.provider) && !source.retired;
/** What "Select all" turns on: a site that forbids scanning, or a board that is gone, would only fail again. */
const worthSelecting = (source: Source): boolean => canScan(source) && !["robots", "gone", "no_adapter"].includes(sourceState(source));
/** Switched off by the app after repeated failures, and worth another try: robots.txt would only say no again. */
export const canReEnable = (source: Source): boolean => Boolean(source.auto_disabled) && canScan(source) && sourceState(source) !== "robots";

/** Ids whose switch really changes. Rows that stay as they are must not be sent: the API marks every row it gets as the user's own choice. */
export const idsToSwitch = (sources: readonly Source[], on: boolean): number[] =>
  sources.filter((s) => (on ? !s.enabled && worthSelecting(s) : s.enabled)).map((s) => s.id);

export function countStates(sources: readonly Source[]): Array<[SourceState, number]> {
  const states = sources.map(sourceState);
  return STATE_ORDER.map((state): [SourceState, number] => [state, states.filter((s) => s === state).length]).filter(([, n]) => n > 0);
}

export const ALL = "all";
export interface Filters { query: string; state: string; sector: string; region: string; provider: string }
export const NO_FILTERS: Filters = { query: "", state: ALL, sector: ALL, region: ALL, provider: ALL };
export type Facet = "sector" | "region" | "provider";

const REGION_NAMES: Record<string, string> = { uae: "United Arab Emirates" };
const facetValue = (source: Source, facet: Facet): string => (facet === "region" && source.scope === "custom" ? "custom" : (source[facet] ?? "none"));
export function facetName(facet: Facet, value: string): string {
  if (value === "custom") return "Added by you";
  if (value === "none") return facet === "provider" ? "No reader" : "Other";
  if (facet === "region") return REGION_NAMES[value] ?? value.toUpperCase();
  const text = value.replaceAll("-", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
/** The values of one field with how many sources have each, by name. */
export function facetOptions(sources: readonly Source[], facet: Facet): Array<{ value: string; name: string; count: number }> {
  const counts = new Map<string, number>();
  for (const source of sources) counts.set(facetValue(source, facet), (counts.get(facetValue(source, facet)) ?? 0) + 1);
  return [...counts].map(([value, count]) => ({ value, name: facetName(facet, value), count })).sort((a, b) => a.name.localeCompare(b.name));
}

export function applyFilters(sources: readonly Source[], f: Filters): Source[] {
  const words = f.query.trim().toLowerCase();
  return sources.filter((s) =>
    `${s.name} ${(s.sector ?? "").replaceAll("-", " ")}`.toLowerCase().includes(words) &&
    (f.state === ALL || sourceState(s) === f.state) &&
    (["sector", "region", "provider"] as const).every((facet) => f[facet] === ALL || facetValue(s, facet) === f[facet]));
}
