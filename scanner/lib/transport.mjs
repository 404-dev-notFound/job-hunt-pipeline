// The scanner's only outbound HTTP path.
//
// Adapted in part from the MIT-licensed HTTP helpers listed in vendor/VENDOR.md
// (body cap, retry-friendly error shape, TLS 1.3-only pool for Workday).
//
// Guarantees, each covered by test/ssrf.test.mjs and test/caps.test.mjs:
//  - https only, default port only, no credentials, no IP literals, no internal names;
//  - every dial goes through `guardedLookup`: ALL resolved addresses must be public and the
//    address that was validated is the address that is dialled (no re-resolution gap);
//  - redirects are never followed here (follow mode does not exist); lib/follow.mjs walks them hop by hop;
//  - response bodies are read under a byte cap on the DECODED stream (gzip/brotli bombs abort);
//  - content-type allowlist (json, xml, html, text);
//  - per-request timeout plus a per-scope abort signal;
//  - one request at a time per host, at least `minIntervalMs` apart (default 1 s);
//  - after a 429 the host gets no request from anyone until its Retry-After has passed (5 s without the header);
//  - every request is reported as a host-only `net` hit (never path, query or body).

import { lookup as dnsLookup } from "node:dns/promises";
import { Agent, fetch as undiciFetch } from "undici";
import { blockedHostnameReason, blockedError, isBlockedAddress } from "./ip-guard.mjs";
import { USER_AGENT } from "./user-agent.mjs";
import { scope } from "./scope.mjs";
import { parseRetryAfterMs } from "../vendor/providers/_http.mjs";

export const DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024;
export const HARD_MAX_BODY_BYTES = 16 * 1024 * 1024;
export const MAX_ERROR_BODY_BYTES = 64 * 1024;
export const DEFAULT_TIMEOUT_MS = 15_000;
export const MAX_TIMEOUT_MS = 60_000;
export const MAX_REDIRECTS = 5;
export const DEFAULT_MIN_INTERVAL_MS = 1_000;
export const DEFAULT_COOLDOWN_MS = 5_000; // after a 429 without a usable Retry-After
export const MAX_COOLDOWN_WAIT_MS = 60_000; // a longer cooldown is not waited out: requests to the host fail at once
export const MAX_COOLDOWN_MS = 60 * 60 * 1000; // a hostile Retry-After cannot shut a host out for longer

const ALLOWED_CONTENT_TYPE =
  /^(?:application\/(?:[a-z0-9.+-]*\+)?json|application\/(?:x-)?ndjson|application\/(?:[a-z0-9.+-]*\+)?xml|application\/rss\+xml|application\/atom\+xml|application\/xhtml\+xml|text\/[a-z0-9.+-]+)$/i;
const FORBIDDEN_REQUEST_HEADERS = new Set(["host", "content-length", "connection", "transfer-encoding", "upgrade", "te", "proxy-authorization"]);
const TLS_MIN_VERSIONS = new Set(["TLSv1.2", "TLSv1.3"]);
const HOST_LABEL = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$/;

/** undici wraps dial failures in `TypeError: fetch failed`; surface our own coded errors and DNS codes. */
function unwrapDialError(err) {
  const cause = err?.cause;
  if (cause?.code === "SCANNER_BLOCKED_ADDRESS") return cause;
  if (cause?.code && !err.code) err.code = cause.code;
  return err;
}

/** @param {string} code @param {string} message @param {object} [extra] */
function codedError(code, message, extra = {}) {
  const err = new Error(message);
  err.code = code;
  return Object.assign(err, extra);
}

export function contentTypeAllowed(header) {
  if (header === null || header === undefined || header === "") return true; // body is only ever parsed as text
  const mime = String(header).split(";")[0].trim();
  return ALLOWED_CONTENT_TYPE.test(mime);
}

/** @param {unknown} value */
export function resolveMaxBytes(value) {
  if (value === undefined || value === null) return DEFAULT_MAX_BODY_BYTES;
  const n = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(n) || Math.floor(n) <= 0) throw new TypeError(`maxBytes must be a positive finite number, got ${JSON.stringify(value)}`);
  return Math.min(Math.floor(n), HARD_MAX_BODY_BYTES);
}

function resolveTimeout(value) {
  if (value === undefined || value === null) return DEFAULT_TIMEOUT_MS;
  const n = Number(value);
  if (!Number.isFinite(n) || n < 1) return DEFAULT_TIMEOUT_MS;
  return Math.min(n, MAX_TIMEOUT_MS);
}

/** Host as the contract's NetHit pattern wants it, or null when it cannot be represented. */
export function netHost(hostname) {
  const host = String(hostname ?? "").toLowerCase().replace(/\.$/, "");
  return host.length <= 253 && HOST_LABEL.test(host) ? host : null;
}

/**
 * Multi-tenant ATS and career-site platforms: every tenant is a subdomain of one shared infrastructure, so they
 * are paced together (politeness: the platform sees one client, not one per tenant).
 */
const SHARED_PLATFORM_SUFFIXES = [
  "teamtailor.com", "recruitee.com", "pinpointhq.com", "oraclecloud.com", "myworkdayjobs.com", "myworkdaysite.com", "greenhouse.io",
  "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com", "successfactors.com", "successfactors.eu", "jobs2web.com",
  "avature.net", "eightfold.ai",
];

/** The key one request is paced under: a shared platform's suffix, else the hostname itself. */
export function paceKeyFor(hostname) {
  const host = String(hostname).toLowerCase().replace(/\.$/, "");
  for (const suffix of SHARED_PLATFORM_SUFFIXES) if (host === suffix || host.endsWith(`.${suffix}`)) return suffix;
  return host;
}

/** Per-host serialiser: one request at a time per host, `minMs` apart (end of one to start of next). */
export function makeHostPacer({ minMs = DEFAULT_MIN_INTERVAL_MS, now = Date.now, sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {}) {
  const tails = new Map();
  const lastEnd = new Map();
  return async function pace(host, fn) {
    const prev = tails.get(host) ?? Promise.resolve();
    let release = () => {};
    const mine = new Promise((r) => { release = r; });
    tails.set(host, mine);
    await prev;
    try {
      const last = lastEnd.get(host);
      const wait = last === undefined ? 0 : last + minMs - now();
      if (wait > 0) await sleep(wait);
      return await fn();
    } finally {
      lastEnd.set(host, now());
      if (tails.get(host) === mine) tails.delete(host);
      release();
    }
  };
}

/**
 * Read a body as UTF-8 text under a cap on decoded bytes. Throws `response_too_large`,
 * or returns the head when `truncate` is set (error bodies).
 */
export async function readBodyCapped(res, maxBytes, { truncate = false } = {}) {
  const declared = Number(res.headers.get("content-length"));
  if (!truncate && Number.isFinite(declared) && declared > maxBytes) {
    try { await res.body?.cancel?.(); } catch { /* keep the size error */ }
    throw codedError("response_too_large", `body exceeds ${maxBytes} bytes (content-length ${declared})`, { maxBytes });
  }
  const reader = res.body?.getReader?.();
  if (!reader) return { text: "", bytes: 0 };
  const chunks = [];
  let total = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.length;
      if (total > maxBytes) {
        if (!truncate) throw codedError("response_too_large", `body exceeds ${maxBytes} bytes`, { maxBytes });
        const keep = maxBytes - (total - value.length);
        if (keep > 0) chunks.push(Buffer.from(value).subarray(0, keep));
        break;
      }
      chunks.push(Buffer.from(value));
    }
  } finally {
    try { await reader.cancel(); } catch { /* already closed */ }
  }
  return { text: Buffer.concat(chunks).toString("utf8"), bytes: total };
}

/**
 * @typedef {object} TransportOptions
 * @property {(hostname: string) => Promise<{address: string, family: number}[]>} [lookup] resolver, all addresses
 * @property {string} [userAgent]
 * @property {number} [minIntervalMs]
 * @property {() => number} [now]
 * @property {(ms: number) => Promise<void>} [sleep]
 * @property {Function} [pacer] replaces the per-host pacer (tests)
 */

/** What the strict transport the service uses allows: nothing beyond public https. */
const STRICT_POLICY = Object.freeze({ allowLoopback: false, allowHttp: false });

/** The only transport the service creates: public https on port 443, nothing else. */
export function createTransport(options = {}) {
  return buildTransport(options, STRICT_POLICY);
}

/**
 * Build a transport with an explicit policy. Production code must use `createTransport`; only test helpers pass
 * a looser policy (loopback and plain http, to talk to a local server). tools/lint.mjs fails the build if any
 * shipped file other than this one mentions `buildTransport`.
 * @param {TransportOptions} options
 * @param {{allowLoopback: boolean, allowHttp: boolean}} policy
 */
export function buildTransport(options, policy) {
  const {
    lookup = (hostname) => dnsLookup(hostname, { all: true, verbatim: true }),
    userAgent = USER_AGENT,
    minIntervalMs = DEFAULT_MIN_INTERVAL_MS,
    now = Date.now,
    sleep = (ms) => new Promise((r) => setTimeout(r, ms)),
  } = options;
  const allowLoopback = policy.allowLoopback === true;
  const allowHttp = policy.allowHttp === true;
  const pace = options.pacer ?? makeHostPacer({ minMs: minIntervalMs, now, sleep });
  /** @type {Map<string, Agent>} */
  const agents = new Map();
  /** Pace key -> time before which the host asked not to be called. @type {Map<string, number>} */
  const cooldowns = new Map();

  /** Runs inside the host's turn, so every queued request sees the cooldown set by the one before it. */
  async function respectCooldown(key) {
    const left = (cooldowns.get(key) ?? 0) - now();
    if (left <= 0) {
      cooldowns.delete(key);
      return;
    }
    if (left > MAX_COOLDOWN_WAIT_MS) {
      throw codedError("host_cooldown", "HTTP 429 (the host asked to be left alone for longer)", { status: 429, retryAfter: String(Math.ceil(left / 1000)) });
    }
    await sleep(left);
  }

  function startCooldown(key, retryAfter) {
    const ms = parseRetryAfterMs(retryAfter) ?? DEFAULT_COOLDOWN_MS;
    cooldowns.set(key, now() + Math.min(ms, MAX_COOLDOWN_MS));
  }

  /**
   * Validate a resolved set and return the address to dial. Exported for the agent and tests.
   * @param {string} hostname
   */
  async function resolveGuarded(hostname) {
    const answers = await lookup(hostname);
    if (!Array.isArray(answers) || answers.length === 0) throw codedError("ENOTFOUND", `host ${hostname} did not resolve`);
    if (!allowLoopback) {
      for (const a of answers) if (isBlockedAddress(a.address)) throw blockedError(hostname, "non_public_address", a.address);
    }
    return answers;
  }

  /** net.connect `lookup` hook: validates every answer, dials exactly what was validated. */
  function guardedLookup(hostname, opts, cb) {
    const callback = typeof opts === "function" ? opts : cb;
    const wantAll = typeof opts === "object" && opts !== null && opts.all === true;
    resolveGuarded(hostname).then(
      (answers) => (wantAll ? callback(null, answers.map((a) => ({ address: a.address, family: a.family }))) : callback(null, answers[0].address, answers[0].family)),
      (err) => callback(err),
    );
  }

  function agentFor(minVersion) {
    const key = minVersion ?? "";
    let agent = agents.get(key);
    if (!agent) {
      agent = new Agent({
        connect: { lookup: guardedLookup, ...(minVersion ? { minVersion } : {}) },
        headersTimeout: MAX_TIMEOUT_MS,
        bodyTimeout: MAX_TIMEOUT_MS,
        maxRedirections: 0,
        connections: 8,
      });
      agents.set(key, agent);
    }
    return agent;
  }

  /** Static checks on a URL before any DNS or socket work. @returns {URL} */
  function checkUrl(raw) {
    let url;
    try { url = new URL(String(raw)); } catch { throw codedError("invalid_url", "invalid URL"); }
    const httpOk = url.protocol === "https:" || (allowHttp && url.protocol === "http:");
    if (!httpOk) throw blockedError(url.hostname || "?", "scheme_not_allowed");
    if (url.username || url.password) throw blockedError(url.hostname, "credentials_in_url");
    if (!allowLoopback) {
      if (url.port && url.port !== "443") throw blockedError(url.hostname, "port_not_allowed");
      const reason = blockedHostnameReason(url.hostname);
      if (reason) throw blockedError(url.hostname, reason);
    }
    return url;
  }

  function report(url, status, bytes) {
    const store = scope.getStore();
    const host = netHost(url.hostname);
    if (store?.onHit && host) store.onHit({ host, status: String(status).slice(0, 40), bytes: Math.max(0, bytes | 0) });
  }

  /**
   * One HTTP exchange. Redirects are never followed here: `redirect: "error"` (default) throws on a 3xx,
   * `redirect: "manual"` returns it. Callers that must follow redirects (fetch-posting, liveness) do it hop
   * by hop in lib/follow.mjs so each hop is URL-policy and robots checked; any other value is a bug.
   * @returns {Promise<{status: number, headers: Headers, text: string, bytes: number, finalUrl: string, statusText: string}>}
   */
  async function exchange(rawUrl, opts = {}) {
    const redirect = opts.redirect ?? "error";
    if (redirect !== "error" && redirect !== "manual") throw new TypeError(`redirect must be "error" or "manual", got ${JSON.stringify(redirect)}`);
    const maxBytes = resolveMaxBytes(opts.maxBytes);
    const timeoutMs = resolveTimeout(opts.timeoutMs);
    if (opts.tlsMinVersion !== undefined && !TLS_MIN_VERSIONS.has(opts.tlsMinVersion)) {
      throw new TypeError(`tlsMinVersion must be one of ${[...TLS_MIN_VERSIONS].join(", ")}`);
    }
    const url = checkUrl(rawUrl);
    const key = paceKeyFor(url.hostname);
    const { res, text, bytes } = await pace(key, async () => {
      await respectCooldown(key);
      const out = await singleRequest(url, { ...opts, method: opts.method ?? "GET", body: opts.body ?? null, maxBytes, timeoutMs });
      if (out.res.status === 429) startCooldown(key, out.res.headers.get("retry-after"));
      return out;
    });
    const isRedirect = res.status >= 300 && res.status < 400 && res.headers.get("location");
    if (isRedirect && redirect === "error") {
      throw Object.assign(new TypeError("redirect refused"), { code: "redirect_refused", status: undefined, location: res.headers.get("location") });
    }
    return { status: res.status, statusText: res.statusText, headers: res.headers, text, bytes, finalUrl: url.href };
  }

  async function singleRequest(url, { method, body, headers, maxBytes, timeoutMs, tlsMinVersion }) {
    const requestHeaders = new Headers();
    for (const [k, v] of Object.entries(headers ?? {})) {
      if (!FORBIDDEN_REQUEST_HEADERS.has(k.toLowerCase())) requestHeaders.set(k, String(v));
    }
    if (!requestHeaders.has("user-agent")) requestHeaders.set("user-agent", userAgent);
    if (!requestHeaders.has("accept-encoding")) requestHeaders.set("accept-encoding", "gzip, deflate, br");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    const scopeSignal = scope.getStore()?.signal;
    const signal = scopeSignal ? AbortSignal.any([controller.signal, scopeSignal]) : controller.signal;
    let status = "error";
    let bytes = 0;
    try {
      const res = await undiciFetch(url, { method, headers: requestHeaders, body, redirect: "manual", signal, dispatcher: agentFor(tlsMinVersion) });
      status = res.status;
      let text = "";
      if (res.ok) {
        if (!contentTypeAllowed(res.headers.get("content-type"))) {
          try { await res.body?.cancel?.(); } catch { /* ignore */ }
          throw codedError("unsupported_content_type", `content-type ${res.headers.get("content-type")} is not allowed`);
        }
        const read = await readBodyCapped(res, maxBytes);
        text = read.text;
        bytes = read.bytes;
      } else {
        const read = await readBodyCapped(res, MAX_ERROR_BODY_BYTES, { truncate: true });
        text = read.text;
        bytes = read.bytes;
      }
      return { res, text, bytes };
    } catch (rawErr) {
      const err = unwrapDialError(rawErr);
      if (controller.signal.aborted && !scopeSignal?.aborted && err && typeof err === "object") err.timedOut = true;
      if (typeof status !== "number") status = err?.code === "SCANNER_BLOCKED_ADDRESS" ? "blocked" : err?.timedOut ? "timeout" : err?.code === "response_too_large" ? "too_large" : "error";
      throw err;
    } finally {
      clearTimeout(timer);
      report(url, status, bytes);
    }
  }

  /**
   * Request with provider-style semantics: non-2xx throws an HttpError carrying status/body/retryAfter/location,
   * except under `redirect: 'manual'` where a 3xx is returned.
   */
  async function request(url, opts = {}) {
    const out = await exchange(url, opts);
    const redirectOk = opts.redirect === "manual" && out.status >= 300 && out.status < 400;
    if (out.status >= 200 && out.status < 300) return out;
    if (redirectOk) return out;
    const err = new Error(`HTTP ${out.status}${out.statusText ? ` ${out.statusText}` : ""}`);
    err.status = out.status;
    err.body = out.text;
    err.retryAfter = out.headers.get("retry-after");
    err.location = out.headers.get("location");
    throw err;
  }

  const boardText = (text) => String(text).replace(/^﻿/, "");

  /** Provider-facing context: the method names the vendored providers call. */
  function makeContext() {
    return {
      transport: "http",
      async fetchText(url, opts = {}) {
        return (await request(url, opts)).text;
      },
      async fetchJson(url, opts = {}) {
        const { text } = await request(url, opts);
        return JSON.parse(boardText(text));
      },
      async fetchResponse(url, opts = {}) {
        const out = await request(url, { redirect: "error", ...opts });
        const nullBody = out.status === 204 || out.status === 205 || out.status === 304;
        return new Response(nullBody ? null : out.text, { status: out.status, statusText: out.statusText, headers: out.headers });
      },
      /** Raw headers + status with a bounded body; never throws on 4xx/5xx (used by robots and liveness). */
      async fetchRaw(url, opts = {}) {
        try {
          return await exchange(url, { redirect: "manual", ...opts });
        } catch (err) {
          if (Number.isInteger(err?.status)) return { status: err.status, headers: new Headers(), text: err.body ?? "", bytes: 0, finalUrl: String(url) };
          throw err;
        }
      },
    };
  }

  return {
    request,
    exchange,
    makeContext,
    guardedLookup,
    resolveGuarded,
    checkUrl,
    /** Run `fn` with a per-scope abort signal and net-hit recorder. */
    withScope: (store, fn) => scope.run(store, fn),
    async close() {
      await Promise.all([...agents.values()].map((a) => a.close().catch(() => {})));
      agents.clear();
    },
  };
}

