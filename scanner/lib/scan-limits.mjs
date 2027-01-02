// Every bound on how much one scan may read, in one place, plus the meter that enforces them.
//
// Providers walk a board to its end and do not count requests: the meter wraps their fetch functions, counts every
// attempt (retries included) and refuses the next one once a budget is spent. A refusal is an ordinary failed page to
// the provider, so it keeps the postings it already has; the reason ends up in the source's `truncation_reason`.

import { paceKeyFor } from "./pace-key.mjs";
import { boardTruncation } from "../vendor/lib/board-truncation.mjs";

export const LIMITS = Object.freeze({
  requestsPerSource: 150,
  requestsPerHost: 600, // one host, or one shared platform (every tenant of myworkdayjobs.com together), per scan
  requestsPerRun: 5000,
  postingsPerSource: 5000,
  sourceTimeMs: 300_000, // the source is aborted here
  softTimeShare: 0.8, // no new page is asked for after this share, so what was read is kept instead of lost to the abort
});

// What a provider can only call "a page failed"; the meter knows why it failed.
const VAGUE = new Set(["fetch-error", "cap-or-fetch-error", "incomplete", "transient"]);
const RENAMED = { cap: "page-cap", budget: "time-budget", structural: "page-cap" };
// The postings are all there, only their texts are missing: the pipeline reads those one by one later.
const NOT_A_SHORT_READ = new Set(["descriptions-omitted"]);

/** Request counters shared by every source of one scan. */
export function createRunBudget(limits = LIMITS) {
  return { limits, total: 0, hosts: new Map() };
}

function reasonOfError(err) {
  if (err?.code === "scan_limit") return err.reason;
  if (err?.status === 429) return "rate-limited";
  if (err?.code === "response_too_large") return "response-too-large";
  return "fetch-error";
}

/**
 * Wrap a provider context so its requests are counted and bounded.
 * @param {Record<string, any>} ctx
 * @param {{ run: ReturnType<typeof createRunBudget>, softDeadline: number, deadlineReason: string, now: () => number }} opts
 * @returns {{ ctx: Record<string, any>, stats: { requests: number, pages: number, refused: string | null, failure: string | null } }}
 */
export function meterContext(ctx, { run, softDeadline, deadlineReason, now }) {
  const stats = { requests: 0, pages: 0, refused: null, failure: null };
  const { limits } = run;
  let rateLimits = 0;
  const overLimit = (host) => {
    if (rateLimits >= 2) return "rate-limited";
    if (run.total >= limits.requestsPerRun) return "run-budget";
    if ((run.hosts.get(host) ?? 0) >= limits.requestsPerHost) return "host-budget";
    if (stats.requests >= limits.requestsPerSource) return "request-budget";
    if (now() >= softDeadline) return deadlineReason;
    return null;
  };
  const metered = { ...ctx };
  for (const name of ["fetchJson", "fetchText", "fetchResponse"]) {
    if (typeof ctx[name] !== "function") continue;
    metered[name] = async (url, opts) => {
      const host = paceKeyFor(new URL(url).hostname);
      const reason = overLimit(host);
      if (reason) {
        stats.refused = reason;
        stats.failure = reason;
        throw Object.assign(new Error(`scan limit reached (${reason})`), { code: "scan_limit", reason });
      }
      stats.requests++;
      run.total++;
      run.hosts.set(host, (run.hosts.get(host) ?? 0) + 1);
      try {
        const out = await ctx[name](url, opts);
        stats.pages++;
        stats.failure = null;
        return out;
      } catch (err) {
        stats.failure = reasonOfError(err);
        if (stats.failure === "rate-limited" && ++rateLimits >= 2) stats.refused = "rate-limited";
        throw err;
      }
    };
  }
  return { ctx: metered, stats };
}

/**
 * Why a board was not read to its end, as a contract `truncation_reason`; null when it was.
 * @param {any[]} jobs what the provider returned
 * @param {{ refused: string | null, failure: string | null }} stats
 * @param {typeof LIMITS} [limits]
 */
export function truncationReason(jobs, stats, limits = LIMITS) {
  const tag = boardTruncation(jobs);
  if (stats.refused) return stats.refused; // also when the provider swallowed the refusal
  if (tag && !NOT_A_SHORT_READ.has(tag.reason)) {
    if (VAGUE.has(tag.reason)) return stats.failure ?? "fetch-error";
    const reason = RENAMED[tag.reason] ?? tag.reason;
    return /^[a-z][a-z-]{0,39}$/.test(reason) ? reason : "page-cap";
  }
  return jobs.length > limits.postingsPerSource ? "posting-cap" : null;
}

/** The same for a source that failed: only a limit or an oversize answer says there was more to read. */
export function failureReason(stats, { aborted, deadlineReason }) {
  if (stats.refused) return stats.refused;
  if (aborted) return deadlineReason;
  if (stats.failure === "response-too-large") return stats.failure;
  return null;
}
