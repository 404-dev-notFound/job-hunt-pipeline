// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// Transport shim for the vendored providers. The real transport (SSRF guard, caps, pacing, robots)
// lives in scanner/lib/transport.mjs and reaches providers through `ctx`; this module keeps only the
// retry/sleep helpers the providers import. The browser-like User-Agent constants are mapped to the
// scanner's honest User-Agent.

import { USER_AGENT } from '../../lib/user-agent.mjs';
import { currentAbortSignal } from '../../lib/scope.mjs';

export const BROWSER_LIKE_USER_AGENT = USER_AGENT;
export const MACOS_BROWSER_LIKE_USER_AGENT = USER_AGENT;

let streamImpl = null;
/** Wire the transport's streaming reader (workable's bulk feed). Unset: fetchTextStream refuses. */
export function configureStream(fn) { streamImpl = fn; }
export async function fetchTextStream(url, opts, onText) {
  if (!streamImpl) throw new Error('fetchTextStream is not available in the scanner');
  return streamImpl(url, opts, onText);
}

/** Scanner patch: limits for a board that arrives whole in one response. The scanner runs in 384 MiB. */
export const WHOLE_BOARD_OPTS = Object.freeze({ maxBytes: 8 * 1024 * 1024, timeoutMs: 30_000 });

/** Jitter added to a backoff so concurrent retries don't re-collide in lockstep. */
const JITTER_MS = 250;

/**
 * Retry policy shared by providers that paginate a large board.
 *
 * Two retries = three total attempts, matching what #2506 asked for. Not every
 * provider wants this exact cadence — workday.mjs and oraclecloud.mjs pass
 * `{ retries: 3 }` explicitly to keep their own tuning — which is why the
 * policy is a parameter rather than baked in.
 */
const RETRY_DEFAULTS = { retries: 2, baseDelayMs: 500, maxDelayMs: 8_000 };

/**
 * undici's `err.cause.message` for a `fetch(url, { redirect: 'error' })` that
 * met a 3xx — the shape every provider's mandatory SSRF guard (#1440) produces
 * on a refused redirect. Not documented anywhere; pinned here (and by the test
 * in tests/providers/_http.test.mjs) so a future Node/undici bump that changes
 * the wording fails loudly instead of silently reverting to over-retrying.
 * Present since Node 18.5; older Node reports `cause` as `undefined`, so this
 * check doesn't fire and isRetryableError() falls through to its old
 * (retryable) classification.
 */

/**
 * Awaitable sleep that honours a ctx-supplied clock, so tests never wall-clock
 * wait. `ctx` is the SECOND argument — a swapped `sleep(ctx, ms)` hands an
 * object to `setTimeout` and resolves on the next tick instead of pacing.
 *
 * @param {number} ms - Delay in milliseconds.
 * @param {{ sleep?: (ms: number) => Promise<void> }} [ctx] - Transport context; a
 *   `sleep` clock on it (tests supply one) is awaited instead of `setTimeout`.
 * @returns {Promise<void>}
 */
export function sleep(ms, ctx) {
  if (typeof ctx?.sleep === 'function') return ctx.sleep(ms);
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * sleep(), but resolves at once if `signal` aborts partway — a retry backoff
 * must not keep a board the watchdog has already given up on pending for its
 * full delay (#5570).
 *
 * @param {number} ms
 * @param {{ sleep?: (ms: number) => Promise<void> }} [ctx]
 * @param {AbortSignal | null} [signal]
 * @returns {Promise<void>}
 */
export function abortableSleep(ms, ctx, signal) {
  if (!signal) return sleep(ms, ctx);
  if (signal.aborted) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const onAbort = () => { cleanup(); resolve(); };
    const cleanup = () => signal.removeEventListener('abort', onAbort);
    signal.addEventListener('abort', onAbort, { once: true });
    // Settle with the sleep's own result so a rejecting clock propagates
    // instead of hanging the promise and surfacing as an unhandled rejection.
    Promise.resolve(sleep(ms, ctx)).then(
      (value) => { cleanup(); resolve(value); },
      (err) => { cleanup(); reject(err); },
    );
  });
}

/**
 * Milliseconds from a Retry-After header, in either permitted form (delta
 * seconds or an HTTP-date). Null when absent or unparseable.
 *
 * @param {(string | null | undefined)} value - Raw `Retry-After` header value.
 * @returns {(number | null)}
 */
export function parseRetryAfterMs(value) {
  if (!value) return null;
  const secs = Number(value);
  if (Number.isFinite(secs) && secs >= 0) return secs * 1000;
  const dateMs = Date.parse(value);
  return Number.isFinite(dateMs) ? Math.max(0, dateMs - Date.now()) : null;
}

/**
 * Whether a failure is a redirect refused by the mandatory SSRF guard —
 * `redirect:'error'` meeting a 3xx (#1440). It arrives as a bare TypeError
 * with no `.status`, indistinguishable by shape from a timeout or a DNS
 * failure, and only `err.cause.message` tells them apart.
 *
 * Exported because the verdict has two consumers, not one. isRetryableError()
 * below needs it to stop retrying; discover-ats.mjs needs it to stop telling a
 * human to re-run. Before it was shared, those two disagreed about the same
 * error object: the retry layer called it deterministic while the CLI reported
 * "board status unknown — re-run", and 48 of one user's 62 companies were
 * BambooHR answering "no such tenant" with a 302 (#3788).
 *
 * @param {any} err
 * @returns {boolean}
 */
export function isRefusedRedirectError(err) {
  return err?.code === 'redirect_refused';
}

/**
 * Whether a failed request is worth retrying: 429, any 5xx, or a transport
 * error (no status — DNS, connection reset, or an abort that did not spend
 * this request's own timer). A 4xx other than 429 is the server telling us
 * the request itself is wrong, and retrying it just burns time.
 *
 * A timeout that already ran for the full `timeoutMs` is tagged `timedOut`
 * by fetchInContext. Retrying it waits that long again and gets the same
 * abort. Fast transport errors are not tagged, so they still retry.
 *
 * A refused redirect (redirect:'error' meeting a 3xx) surfaces as a bare
 * TypeError with no .status — the same shape as a transient network error —
 * but it's deterministic and will never succeed on retry. See
 * isRefusedRedirectError() above for how it's distinguished.
 *
 * @param {any} err - A thrown value: an Error with an optional `.status`, or anything else.
 * @returns {boolean}
 */
const NON_RETRYABLE_CODES = new Set(['SCANNER_BLOCKED_ADDRESS', 'unsupported_content_type', 'invalid_url', 'too_many_redirects', 'redirect_refused', 'scan_limit']);

export function isRetryableError(err) {
  const status = err?.status;
  if (status === 429) return true;
  if (typeof status === 'number' && status >= 500) return true;
  if (isRefusedRedirectError(err)) return false;
  // Policy refusals are deterministic: retrying a blocked address or a refused type never helps.
  if (NON_RETRYABLE_CODES.has(err?.code)) return false;
  // A body over the cap is not a transient failure: the same response would be
  // refused again, so retrying only downloads the oversize body a second and
  // third time. The size error carries no status, so without this it would
  // fall through to the network-error case below.
  if (err?.code === 'response_too_large') return false;
  // Checked after 429 / 5xx so a status the server actually sent still wins.
  if (err?.timedOut === true) return false;
  return status === undefined; // network error / abort that did not spend the timer
}

/**
 * Bounded retry on transient failures, around any request.
 *
 * Shared by every provider that retries a fetch (a16z-speedrun-talent.mjs,
 * workday.mjs, oraclecloud.mjs, each via its own `policy` override — see
 * RETRY_DEFAULTS above) so all of them get the same mature semantics —
 * exponential backoff, jitter, and a Retry-After that is honoured, except that
 * a hostile or misconfigured `Retry-After: 86400` ends the retries instead of
 * stalling a sweep — instead of each one re-deriving them independently.
 *
 * Deliberately does NOT decide what happens when retries are exhausted: it
 * rethrows, and the caller chooses. That policy genuinely differs per provider
 * — workday truncates the tenant with a warning and keeps the pages it has,
 * while a16z must fail loudly rather than return a silent partial board. The
 * rethrown error carries `.attempts` (how many requests were actually made)
 * so a caller logging a summary doesn't have to assume the full `retries + 1`
 * — a non-retryable error can end the loop after just one.
 *
 * Nothing in the loop ever inspected the response body, so it is parameterised
 * by the request rather than duplicated per content type: `fetchJsonWithRetry`
 * and `fetchTextWithRetry` are the same policy over a different transport call.
 * Splitting them into two copies is how the entity decoders drifted (#1555,
 * #1639).
 *
 * @param {() => Promise<any>} request - Performs one attempt.
 * @param {{ sleep?: (ms: number) => Promise<void> }} ctx - Transport context (may supply a test clock).
 * @param {{ retries?: number, baseDelayMs?: number, maxDelayMs?: number }} [policy]
 * @returns {Promise<any>} Whatever `request` resolves to on its first success.
 */
async function withRetry(request, ctx, policy = {}) {
  const { retries, baseDelayMs, maxDelayMs } = { ...RETRY_DEFAULTS, ...policy };
  let lastErr;
  for (let attempt = 0; attempt <= retries; attempt++) {
    try {
      return await request();
    } catch (err) {
      lastErr = err;
      // A rejection isn't guaranteed to be an object — assigning a property to
      // a primitive (a string, a number) throws in strict mode (ESM always is),
      // which would replace the real rejection with an unrelated TypeError
      // right here in the catch, before any caller sees it.
      if (err !== null && (typeof err === 'object' || typeof err === 'function')) err.attempts = attempt + 1;
      // A board whose watchdog has already fired must not keep retrying: that is
      // the 4-attempts-per-slice storm a timed-out Workday board left running in
      // the background (#5570). The abort is terminal, not a transient failure.
      if (attempt === retries || !isRetryableError(err) || currentAbortSignal()?.aborted) throw err;
      // Cap the backoff at maxDelayMs MINUS the jitter, so the jittered total
      // still honours the policy limit. Clamping the sum instead would erase
      // the jitter exactly at the cap — where every retry has converged on the
      // same delay and de-synchronising them matters most.
      //
      // The jitter itself is clamped to maxDelayMs first: a caller passing a
      // maxDelayMs below JITTER_MS would otherwise drive the backoff negative
      // and hand ctx.sleep a negative delay.
      const jitterMs = Math.min(JITTER_MS, Math.max(0, maxDelayMs));
      const ceiling = Math.max(0, maxDelayMs - jitterMs);
      const backoff = Math.min(baseDelayMs * 2 ** attempt, ceiling);
      const retryAfterMs = parseRetryAfterMs(err?.retryAfter);
      // Scanner patch: a longer Retry-After is obeyed by giving up, not by retrying before it has passed.
      if (retryAfterMs !== null && retryAfterMs > maxDelayMs * 4) throw err;
      const delayMs = retryAfterMs !== null
        ? retryAfterMs
        : backoff + Math.random() * jitterMs;
      // Interruptible: if the board's watchdog fires during the backoff, stop
      // waiting and give up rather than sleeping out the delay and then issuing
      // a doomed attempt (#5570).
      await abortableSleep(delayMs, ctx, currentAbortSignal());
      if (currentAbortSignal()?.aborted) throw lastErr;
    }
  }
  throw lastErr;
}

/**
 * Fetch JSON with bounded retry on transient failures.
 *
 * @param {{ fetchJson: (url: string, opts?: FetchOptions) => Promise<any>, sleep?: (ms: number) => Promise<void> }} ctx - Transport context.
 * @param {string} url - Absolute URL.
 * @param {FetchOptions} [opts] - Passed through to ctx.fetchJson.
 * @param {{ retries?: number, baseDelayMs?: number, maxDelayMs?: number }} [policy]
 * @returns {Promise<any>} Parsed JSON.
 */
export async function fetchJsonWithRetry(ctx, url, opts = {}, policy = {}) {
  return withRetry(() => ctx.fetchJson(url, opts), ctx, policy);
}

/**
 * Fetch text with bounded retry on transient failures.
 *
 * Same policy as the JSON form; exists because rate limiting is not a property
 * of the content type. jobvite's XML feed answers `429 Retry-After: 30` from
 * the second request onward — reliably enough that scanning two tenants
 * back-to-back trips it — and a scraped HTML board is just as capable of a
 * transient 5xx as a JSON API. Also used by providers that resolve config
 * (e.g. a board id) from a one-shot page fetch before pagination even starts
 * — that single request used to have no retry at all, so a single
 * DNS/TLS/connection blip on it failed the whole provider before a single
 * page was ever fetched.
 *
 * @param {{ fetchText: (url: string, opts?: FetchOptions) => Promise<string>, sleep?: (ms: number) => Promise<void> }} ctx - Transport context.
 * @param {string} url - Absolute URL.
 * @param {FetchOptions} [opts] - Passed through to ctx.fetchText.
 * @param {{ retries?: number, baseDelayMs?: number, maxDelayMs?: number }} [policy]
 * @returns {Promise<string>} Response body.
 */
export async function fetchTextWithRetry(ctx, url, opts = {}, policy = {}) {
  return withRetry(() => ctx.fetchText(url, opts), ctx, policy);
}

/**
 * Fetch a raw Response (headers included — e.g. Set-Cookie) with bounded
 * retry on transient failures. Same policy as fetchJsonWithRetry /
 * fetchTextWithRetry; exists for providers that need response headers on a
 * retried request (a stateful multi-hop scrape carrying a session cookie
 * across GET/POST steps, e.g. peoplesoft.mjs) instead of just the body.
 *
 * @param {{fetchResponse: Function, sleep?: Function}} ctx - Transport context.
 * @param {string} url - Absolute URL.
 * @param {object} [opts] - Passed through to ctx.fetchResponse.
 * @param {{retries?: number, baseDelayMs?: number, maxDelayMs?: number}} [policy]
 * @returns {Promise<Response>}
 */
export async function fetchResponseWithRetry(ctx, url, opts = {}, policy = {}) {
  return withRetry(() => ctx.fetchResponse(url, opts), ctx, policy);
}
