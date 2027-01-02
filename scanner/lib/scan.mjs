// POST /v1/scan: runs the requested sources and emits contract NDJSON lines.
//
// Lines, in order of occurrence: `net` (every request, as it happens), `job`, one `source_result`
// per source, and a final `summary`. A failing source never fails the scan: it becomes a
// `source_result` with a failure status. A board is read to its end within the bounds of lib/scan-limits.mjs;
// a `source_result` says so (`truncated`, `truncation_reason`) when it was not. A source that still overruns its time
// slice or the scan budget is aborted through the scope signal (the transport and retry helpers observe it).

import { httpsUrl, toScannerJob } from "./map-job.mjs";
import { fitJobLine, fitSmallLine } from "./ndjson.mjs";
import { makeRobotsGate, BoundedPolicyCache } from "./robots.mjs";
import { LIMITS, createRunBudget, failureReason, meterContext, truncationReason } from "./scan-limits.mjs";
import { canonicalJobKey } from "../vendor/lib/url-key.mjs";

export const MAX_SOURCES = 1000;
export const CONCURRENCY = 6;
export const MAX_ENTRY_BYTES = 16 * 1024;

/**
 * How each shipped provider honours robots.txt. Every provider must be listed (a test enforces it):
 *   "gated": reads the careers site itself (pages, and any JSON it serves); the scanner checks robots.txt before every request;
 *   "self":  config-driven or community source that checks robots.txt itself before every request;
 *   "api":   reads a vendor's published JSON/XML API (no page scraping), so there is no page policy to check.
 */
export const ROBOTS_MODE = Object.freeze({
  google: "gated", avature: "gated", successfactors: "gated", radancy: "gated", teamtailor: "gated",
  rss: "self", "json-api": "self", "html-list": "self", "hn-whoishiring": "self", "yc-jobs": "self",
  greenhouse: "api", lever: "api", ashby: "api", workable: "api", smartrecruiters: "api", recruitee: "api", pinpoint: "api",
  oraclecloud: "api", workday: "api", phenom: "api", eightfold: "api", amazon: "api",
});

/** Providers whose page fetches the scanner robots-gates. */
export const HTML_PROVIDERS = new Set(Object.entries(ROBOTS_MODE).filter(([, mode]) => mode === "gated").map(([id]) => id));

const PROVIDER_ID = /^[a-z0-9][a-z0-9-]{0,39}$/;
const SLUG = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const OK_STATUSES = new Set(["reachable", "empty", "partial"]);
const FORBIDDEN_KEYS = new Set(["__proto__", "prototype", "constructor"]);

/** `{ slug }` conveniences from the contract fixtures, expanded to the portals-style URLs the providers read. */
const SLUG_URLS = {
  greenhouse: (s) => `https://job-boards.greenhouse.io/${s}`,
  lever: (s) => `https://jobs.lever.co/${s}`,
  ashby: (s) => `https://jobs.ashbyhq.com/${s}`,
  workable: (s) => `https://apply.workable.com/${s}/`,
  smartrecruiters: (s) => `https://jobs.smartrecruiters.com/${s}`,
  recruitee: (s) => `https://${s}.recruitee.com`,
  teamtailor: (s) => `https://${s}.teamtailor.com`,
  pinpoint: (s) => `https://${s}.pinpointhq.com`,
};

export class RequestError extends Error {}

function isPlainData(value, depth = 0) {
  if (depth > 8) return false;
  if (value === null || ["string", "number", "boolean"].includes(typeof value)) return true;
  if (Array.isArray(value)) return value.length <= 500 && value.every((v) => isPlainData(v, depth + 1));
  if (typeof value === "object") {
    return Object.entries(value).every(([k, v]) => !FORBIDDEN_KEYS.has(k) && isPlainData(v, depth + 1));
  }
  return false;
}

/** Validate a parsed ScanRequest (scanner.schema.json ScanRequest). Throws RequestError. */
export function validateScanRequest(body) {
  const fail = (m) => { throw new RequestError(m); };
  if (!body || typeof body !== "object" || Array.isArray(body)) fail("body must be an object");
  const allowed = new Set(["scan_id", "budget_s", "since_days", "sources"]);
  for (const k of Object.keys(body)) if (!allowed.has(k)) fail(`unknown field ${k}`);
  if (typeof body.scan_id !== "string" || !UUID.test(body.scan_id)) fail("scan_id must be a uuid");
  const budget = body.budget_s ?? 600;
  if (!Number.isInteger(budget) || budget < 1 || budget > 3600) fail("budget_s out of range");
  const since = body.since_days ?? 10;
  if (!Number.isInteger(since) || since < 1 || since > 60) fail("since_days out of range");
  if (!Array.isArray(body.sources) || body.sources.length > MAX_SOURCES) fail("sources must be a list of at most 1000");
  const seen = new Set();
  const sources = body.sources.map((s, i) => {
    if (!s || typeof s !== "object" || Array.isArray(s)) fail(`sources[${i}] must be an object`);
    for (const k of Object.keys(s)) if (!["source_id", "provider", "entry", "max_pages"].includes(k)) fail(`sources[${i}]: unknown field ${k}`);
    if (!Number.isInteger(s.source_id)) fail(`sources[${i}].source_id must be an integer`);
    if (seen.has(s.source_id)) fail(`sources[${i}].source_id is repeated`);
    seen.add(s.source_id);
    if (typeof s.provider !== "string" || !PROVIDER_ID.test(s.provider)) fail(`sources[${i}].provider is invalid`);
    if (!s.entry || typeof s.entry !== "object" || Array.isArray(s.entry) || !isPlainData(s.entry)) fail(`sources[${i}].entry must be a plain object`);
    if (Buffer.byteLength(JSON.stringify(s.entry)) > MAX_ENTRY_BYTES) fail(`sources[${i}].entry is too large`);
    const maxPages = s.max_pages ?? null; // null: read the whole board; a number is a probe that wants only so many pages
    if (maxPages !== null && (!Number.isInteger(maxPages) || maxPages < 1 || maxPages > 10)) fail(`sources[${i}].max_pages out of range`);
    return { source_id: s.source_id, provider: s.provider, entry: structuredClone(s.entry), max_pages: maxPages };
  });
  return { scan_id: body.scan_id, budget_s: budget, since_days: since, sources };
}

/** Provider-ready entry: plain copy, `slug` expanded, `provider` pinned so detect() is never consulted. */
export function prepareEntry(provider, entry) {
  const out = { ...entry, provider };
  if (typeof out.name !== "string") out.name = "";
  if (out.slug !== undefined && SLUG_URLS[provider]) {
    if (typeof out.slug !== "string" || !SLUG.test(out.slug)) throw new RequestError("entry.slug is invalid");
    if (!out.careers_url) out.careers_url = SLUG_URLS[provider](out.slug);
  }
  return out;
}

/** Wrap the fetchers so a robots.txt refusal stops the source (error code robots_disallow, with the gate's own `robotsCode`). */
export function gateHtmlFetches(ctx, gate) {
  for (const name of ["fetchText", "fetchResponse", "fetchJson"].filter((n) => typeof ctx[n] === "function")) {
    const original = ctx[name];
    ctx[name] = async (url, opts) => {
      const verdict = await gate(url);
      if (!verdict.allowed) throw Object.assign(new Error(`robots.txt ${verdict.reason}`), { code: "robots_disallow", robotsCode: verdict.code });
      return original(url, opts);
    };
  }
}

/** robots.txt could not be read right now. We still do not fetch the page, but it is not the site saying no. */
const ROBOTS_UNREACHABLE = new Set(["robots_timeout", "robots_fetch_error", "robots_unresolvable", "robots_http_error"]);

/** Map a thrown error to a contract SourceStatus and optional HTTP status. */
export function classifyError(err) {
  const status = Number.isInteger(err?.status) ? err.status : null;
  const code = err?.code ?? err?.cause?.code;
  if (code === "invalid_config") return { status: "blocked", http: null };
  if (code === "robots_disallow") return { status: ROBOTS_UNREACHABLE.has(err.robotsCode) ? "network" : "robots_disallowed", http: null };
  if (status === 429) return { status: "rate_limited", http: 429 };
  if (status === 401) return { status: "auth", http: 401 };
  if (status === 403) return { status: "blocked", http: 403 };
  if (status === 404 || status === 410) return { status: "slug_gone", http: status };
  if (status !== null && status >= 500) return { status: "server", http: status };
  if (status !== null && status >= 400) return { status: "blocked", http: status };
  if (err?.timedOut || err?.name === "AbortError" || err?.name === "TimeoutError" || code === "ABORT_ERR") return { status: "timeout", http: null };
  if (code === "scan_limit") return { status: "timeout", http: null };
  if (["unknown_provider", "SCANNER_BLOCKED_ADDRESS", "response_too_large", "unsupported_content_type", "redirect_refused", "too_many_redirects"].includes(code)) return { status: "blocked", http: null };
  if (typeof code === "string" && /^(?:ENOTFOUND|EAI_|ECONN|ETIMEDOUT|ENETUNREACH|EHOSTUNREACH|EPIPE|UND_ERR|ERR_TLS|ERR_SSL|CERT|DEPTH_ZERO|UNABLE_TO|SELF_SIGNED)/.test(code)) return { status: "network", http: null };
  if (err instanceof SyntaxError) return { status: "server", http: null };
  return { status: "network", http: null };
}

/** Short machine-readable cause (`ENOTFOUND`) for `source_result.error_code`; undefined when there is none. */
export function reasonCode(value) {
  const text = typeof value === "string" ? value.replace(/[^A-Za-z0-9_-]+/g, "-").slice(0, 60) : "";
  return text === "" ? undefined : text;
}

const lastHttp = (hits) => {
  for (let i = hits.length - 1; i >= 0; i--) {
    const n = Number(hits[i].status);
    if (Number.isInteger(n) && n >= 100 && n <= 599) return n;
  }
  return null;
};

const OLDEST_REAL_DATE = Date.UTC(2000, 0, 1); // map-job.mjs drops an earlier date as unusable: the posting is undated

/** Whether a posting is known to be older than the scan window. An undated one passes. */
function isTooOld(raw, cutoff, now) {
  if (typeof raw?.postedAt === "number" && raw.postedAt >= OLDEST_REAL_DATE) return raw.postedAt < cutoff;
  return typeof raw?.olderThanDays === "number" && now - raw.olderThanDays * 86_400_000 <= cutoff;
}

/**
 * @param {ReturnType<typeof validateScanRequest>} request
 * @param {{ transport: any, providers: Map<string, any>, emit: (line: string) => (void | Promise<void>), now?: () => number,
 *           concurrency?: number, sourceTimeLimitMs?: number, limits?: typeof LIMITS, log?: (msg: string) => void }} deps
 */
export async function runScan(request, deps) {
  const { transport, providers, emit, now = Date.now, concurrency = CONCURRENCY, limits = LIMITS, sourceTimeLimitMs = limits.sourceTimeMs, log = () => {}, signal: outerSignal } = deps;
  const started = now();
  const deadline = started + request.budget_s * 1000;
  const sinceCutoff = started - request.since_days * 86_400_000;
  const ctxBase = transport.makeContext();
  const gate = makeRobotsGate(ctxBase, { cache: new BoundedPolicyCache() });
  const budget = createRunBudget(limits);
  const results = [];
  let cursor = 0;

  async function runSource(src) {
    const t0 = now();
    const hits = [];
    const controller = new AbortController();
    const remaining = deadline - t0;
    let stats = { requests: 0, pages: 0, refused: null, failure: null };
    let count = 0;
    let found = 0;
    const result = (status, http, reason) => ({
      source_id: src.source_id, status, count, elapsed_ms: Math.max(0, now() - t0), http_status: http ?? null,
      truncated: reason !== null, truncation_reason: reason, pages_read: stats.pages, postings_found: found,
    });
    if (remaining <= 0 || outerSignal?.aborted) return result("timeout", null, "run-budget");
    const timeLimit = Math.min(remaining, sourceTimeLimitMs);
    const deadlineReason = remaining < sourceTimeLimitMs ? "run-budget" : "time-budget";
    const onOuterAbort = () => controller.abort();
    outerSignal?.addEventListener("abort", onOuterAbort, { once: true });
    const timer = setTimeout(() => controller.abort(), timeLimit);
    const pending = [];
    const onHit = (hit) => {
      hits.push(hit);
      pending.push(Promise.resolve(emit(fitSmallLine({ type: "net", host: hit.host, purpose: "job_source", status: hit.status, bytes: hit.bytes }))));
    };
    let outcome;
    try {
      const provider = providers.get(src.provider);
      if (!provider) throw Object.assign(new Error("unknown provider"), { code: "unknown_provider" });
      const entry = prepareEntry(src.provider, src.entry);
      const metered = meterContext(ctxBase, { run: budget, softDeadline: t0 + timeLimit * limits.softTimeShare, deadlineReason, now });
      stats = metered.stats;
      // sinceMs lets a newest-first board stop at the first page older than the window. includeUndated: undated postings
      // are kept below. resolvePlaceholders: no extra request per "3 Locations" posting. maxPages only for a probe.
      const ctx = { ...metered.ctx, sinceMs: sinceCutoff, includeUndated: true, resolvePlaceholders: false, ...(src.max_pages === null ? {} : { maxPages: src.max_pages }) };
      if (HTML_PROVIDERS.has(src.provider)) gateHtmlFetches(ctx, gate);
      // A provider that ignores the abort signal must not hold the scan hostage: race it against the abort.
      const aborted = new Promise((_, reject) => controller.signal.addEventListener("abort", () => reject(Object.assign(new Error("source aborted"), { name: "AbortError", timedOut: true })), { once: true }));
      const run = transport.withScope({ signal: controller.signal, onHit, robots: gate }, () => provider.fetch(entry, ctx));
      run.catch(() => {});
      const jobs = await Promise.race([run, aborted]);
      if (!Array.isArray(jobs)) throw new TypeError("provider returned a non-array");
      const seen = new Set();
      for (const raw of jobs.slice(0, limits.postingsPerSource)) {
        // An old posting is counted without mapping it: on a long board that is most of them, and mapping cleans the text.
        const old = isTooOld(raw, sinceCutoff, started);
        const mapped = old ? { job: { url: httpsUrl(raw.url) } } : toScannerJob(raw, entry);
        if (!mapped.job?.url) continue;
        const dedupKey = canonicalJobKey(mapped.job.url) ?? mapped.job.url;
        if (seen.has(dedupKey)) continue;
        seen.add(dedupKey);
        found++;
        if (old) continue;
        const line = fitJobLine({ type: "job", source_id: src.source_id, job: mapped.job });
        if (!line) continue;
        await emit(line);
        count++;
      }
      const reason = truncationReason(jobs, stats, limits);
      // "empty" is a board that lists nothing; one whose postings are all older than the window is reachable with count 0.
      outcome = result(reason ? "partial" : found > 0 ? "reachable" : "empty", lastHttp(hits) ?? 200, reason);
    } catch (err) {
      const c = classifyError(err);
      log(`source ${src.source_id} (${src.provider}): ${c.status}${err?.code ? ` ${err.code}` : ""}`);
      outcome = result(c.status, c.http ?? lastHttp(hits), failureReason(stats, { aborted: controller.signal.aborted, deadlineReason }));
      outcome.error_code = reasonCode(err?.code ?? err?.cause?.code);
    } finally {
      clearTimeout(timer);
      outerSignal?.removeEventListener("abort", onOuterAbort);
      await Promise.all(pending);
    }
    return outcome;
  }

  async function worker() {
    for (;;) {
      const i = cursor++;
      if (i >= request.sources.length) return;
      const r = await runSource(request.sources[i]);
      results.push(r);
      const line = {
        type: "source_result", source_id: r.source_id, status: r.status, count: r.count, elapsed_ms: r.elapsed_ms,
        truncated: r.truncated, pages_read: r.pages_read, postings_found: r.postings_found,
      };
      if (r.truncation_reason !== null) line.truncation_reason = r.truncation_reason;
      if (r.http_status !== null) line.http_status = r.http_status;
      if (r.error_code) line.error_code = r.error_code;
      await emit(fitSmallLine(line));
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, Math.max(1, request.sources.length)) }, worker));
  const failed = results.filter((r) => !OK_STATUSES.has(r.status)).map((r) => ({ source_id: r.source_id, status: r.status }));
  await emit(fitSmallLine({ type: "summary", sources_ok: results.length - failed.length, sources_failed: failed, elapsed_s: Math.round(((now() - started) / 1000) * 100) / 100 }));
  return results;
}
