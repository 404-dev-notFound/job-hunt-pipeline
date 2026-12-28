// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
// Shared guards for the config-driven providers (html-list.mjs, json-api.mjs,
// rss.mjs): one portals.yml entry describes a public listing page, JSON
// endpoint or feed, and these helpers keep every such source inside the same
// safety envelope. The `_` prefix keeps _registry.mjs from loading this file.
//
//   - Source URLs (the listing / API / feed itself) must be public https URLs:
//     no credentials, no IP literal, no localhost / .local / .internal host.
//     The transport (_http.mjs) additionally resolves every hostname under the
//     DNS guard in _ip-guard.mjs and refuses RFC 1918, loopback, link-local and
//     other private addresses, and refuses every redirect (`redirect: 'error'`),
//     so a 3xx can never move a request onto a private address.
//   - Per request: 15 s timeout and a 5 MB body cap (an entry's own
//     `timeout_ms` / `max_response_mb` still win, lib/entry-*.mjs).
//   - Per source: a time budget (default 180 s) checked between requests, and
//     an absolute page ceiling in each provider.
//   - Per host: one request at a time and at least `min_host_interval_ms`
//     (default 1000 ms) between two requests to the same host, across every
//     entry in the process (makeHostPacer); 429/5xx retries honour
//     Retry-After through the shared fetch*WithRetry helpers.
//   - robots.txt is read once per origin per process (robots-check.mjs, the
//     career-ops group, else `*`) and a disallowed listing path is a named
//     `robots_disallow` error; it is never overridden.
//   - Job URLs: http(s) only, no credentials, no IP literal, and only on the
//     listing's registrable domain or a host the entry lists in `allow_hosts`
//     (the employer's known ATS host). Anything else is dropped, not followed.
//   - Fetched text is data, never instructions: titles, locations and company
//     names are stripped of control / zero-width / bidi characters and capped.

import { isIP } from 'node:net';
import { safeEncodeURIComponent } from './_safe-url.mjs';
import { sleep } from './_http.mjs';

export const SOURCE_TIMEOUT_MS = 15_000;
export const SOURCE_MAX_BYTES = 5 * 1024 * 1024;
export const DEFAULT_BUDGET_MS = 180_000;
export const MAX_BUDGET_MS = 180_000;
export const DEFAULT_HOST_INTERVAL_MS = 1_000;
export const MAX_HOST_INTERVAL_MS = 10_000;
export const TITLE_MAX = 200;
export const LOCATION_MAX = 160;
export const COMPANY_MAX = 120;
export const MAX_JOBS_PER_SOURCE = 5_000;
// Pages one listing may be walked. An entry's own `pages.max` can only lower it; the scan's request budget still applies.
export const MAX_PAGES_CAP = 100;

const INVISIBLE_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f­​-‏‪-‮⁠-⁤⁦-⁩﻿]/g;

/**
 * A fetched string made safe to store: invisible characters dropped,
 * whitespace collapsed, capped. Non-string, non-number input gives ''.
 * @param {unknown} value @param {number} [max]
 */
export function sanitizeField(value, max = TITLE_MAX) {
  if (typeof value !== 'string' && typeof value !== 'number') return '';
  const s = String(value).replace(INVISIBLE_RE, '').replace(/[\s ]+/g, ' ').trim();
  return s.length > max ? s.slice(0, max).trim() : s;
}

// Second-level labels under which a country code TLD sells registrations
// (example.co.ae, example.com.au). Enough for the registrable-domain check
// on job links; not a full public-suffix list.
const SECOND_LEVEL = new Set(['co', 'com', 'net', 'org', 'gov', 'ac', 'edu', 'ltd', 'plc', 'or', 'ne', 'go', 'sch', 'mil']);

/** Registrable domain of a hostname (eTLD+1, approximated). @param {string} host */
export function registrableDomain(host) {
  const labels = String(host || '').toLowerCase().replace(/\.$/, '').split('.').filter(Boolean);
  if (labels.length <= 2) return labels.join('.');
  const tld = labels[labels.length - 1];
  const sld = labels[labels.length - 2];
  const take = tld.length === 2 && SECOND_LEVEL.has(sld) ? 3 : 2;
  return labels.slice(-take).join('.');
}

function hostIsPrivateName(host) {
  const h = host.toLowerCase().replace(/\.$/, '');
  return h === 'localhost' || h.endsWith('.localhost') || h.endsWith('.local') || h.endsWith('.internal')
    || h.endsWith('.lan') || h.endsWith('.home.arpa') || !h.includes('.');
}

function hostIsIpLiteral(host) {
  return isIP(String(host).replace(/^\[|\]$/g, '')) !== 0;
}

/**
 * A listing / API / feed URL from portals.yml: public https only.
 * @param {unknown} raw @param {string} field - config field name, for the error
 * @returns {URL}
 */
export function assertSourceUrl(raw, field) {
  let u;
  try { u = new URL(String(raw ?? '').trim()); } catch { throw new Error(`${field} is not a valid URL: ${JSON.stringify(raw)}`); }
  if (u.protocol !== 'https:') throw new Error(`${field} must be an https URL`);
  if (u.username || u.password) throw new Error(`${field} must not carry credentials`);
  if (hostIsIpLiteral(u.hostname)) throw new Error(`${field} must name a public hostname, not an IP address`);
  if (hostIsPrivateName(u.hostname)) throw new Error(`${field} host ${u.hostname} is not a public hostname`);
  u.hash = '';
  return u;
}

/**
 * Resolve a job link found in a listing. Returns '' for anything not safe to
 * record as the posting URL.
 * @param {unknown} raw
 * @param {{ base: string, allowHosts?: string[] }} opts
 */
export function resolveJobUrl(raw, { base, allowHosts = [] }) {
  if (typeof raw !== 'string' || !raw.trim()) return '';
  let u; let b;
  try { b = new URL(base); u = new URL(raw.trim(), b); } catch { return ''; }
  if (u.protocol !== 'https:' && u.protocol !== 'http:') return '';
  if (u.username || u.password) return '';
  const host = u.hostname.toLowerCase();
  // A posting is never served from a bare IP; refusing every literal also
  // covers the private/loopback/link-local ones isBlockedAddress would catch.
  if (hostIsIpLiteral(host) || hostIsPrivateName(host)) return '';
  const allowed = new Set((Array.isArray(allowHosts) ? allowHosts : []).map((h) => String(h).toLowerCase()));
  if (!allowed.has(host) && registrableDomain(host) !== registrableDomain(b.hostname)) return '';
  u.hash = '';
  return u.href;
}

const FORBIDDEN_KEYS = new Set(['__proto__', 'prototype', 'constructor']);

/** Dot-path lookup ("a.b.0.c"); '' returns the object itself. */
export function getPath(obj, path) {
  if (path === '' || path === undefined || path === null) return obj;
  let cur = obj;
  for (const key of String(path).split('.')) {
    if (FORBIDDEN_KEYS.has(key)) return undefined;
    if (cur === null || cur === undefined || typeof cur !== 'object') return undefined;
    if (!Object.prototype.hasOwnProperty.call(cur, key)) return undefined;
    cur = cur[key];
  }
  return cur;
}

/**
 * Fill `{path}` placeholders from `obj`. With `url: true`, a placeholder that
 * is not the whole template is inserted percent-encoded (a host-controlled
 * slug can't add path segments or a query); a whole-template placeholder is
 * returned as is, to be resolved and checked by resolveJobUrl. Separators
 * around an empty value collapse ("{city}, {country}" with no city gives the
 * country alone). In a URL template, an empty placeholder makes the whole
 * result '' (a missing id must not turn into a link to the listing root).
 * @param {string} tpl @param {any} obj @param {{ url?: boolean }} [opts]
 */
const isSeparator = (c) => c === 44 || c === 59 || c === 124 || c === 47 || c === 45 || c === 32 || (c >= 9 && c <= 13) || c === 0xa0 || c === 0xfeff || c === 0x2028 || c === 0x2029;

/** Trim spaces and , ; | / - from both ends of a string in one linear pass each. */
function trimSeparators(text) {
  let start = 0;
  let end = text.length;
  while (start < end && isSeparator(text.charCodeAt(start))) start++;
  while (end > start && isSeparator(text.charCodeAt(end - 1))) end--;
  return text.slice(start, end);
}

export function renderTemplate(tpl, obj, { url = false } = {}) {
  const t = String(tpl ?? '');
  const whole = /^\{([^{}]+)\}$/.exec(t.trim());
  const val = (p) => {
    const v = getPath(obj, p.trim());
    return typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean' ? String(v).slice(0, 4096) : '';
  };
  if (whole) return val(whole[1]);
  let missing = false;
  let out = t.replace(/\{([^{}]+)\}/g, (_, p) => {
    const v = val(p);
    if (!url) return v;
    const enc = v ? safeEncodeURIComponent(v) : null;
    if (!enc) missing = true;
    return enc ?? '';
  });
  if (url && missing) return '';
  // Scanner patch: linear trims (the upstream `[...]+$` alternation was quadratic on a long run of spaces).
  if (!url) out = trimSeparators(out).replace(/,(?:\s*,)+\s*/g, ', ');
  return out;
}

const NOW_SLACK_MS = 2 * 86_400_000;

/**
 * A posting date from the forms listings use. Undefined when absent,
 * unparseable, relative ("2 days ago") or in the future.
 * @param {unknown} value @param {number} [maxFutureMs] @returns {number | undefined}
 */
export function parseDateLoose(value, maxFutureMs = NOW_SLACK_MS) {
  let ms;
  if (typeof value === 'number' && Number.isFinite(value)) {
    ms = value < 1e12 ? value * 1000 : value;
  } else if (typeof value === 'string' && value.trim()) {
    const s = value.trim();
    if (/^\d{9,13}$/.test(s)) return parseDateLoose(Number(s), maxFutureMs);
    if (/\bago\b/i.test(s)) return undefined;
    const parsed = Date.parse(s);
    if (Number.isNaN(parsed)) return undefined;
    ms = parsed;
  } else {
    return undefined;
  }
  if (!Number.isFinite(ms) || ms <= 0) return undefined;
  if (ms > Date.now() + maxFutureMs) return undefined;
  return ms;
}

/**
 * Per-host politeness: requests to one host run one at a time, at least
 * `minMs` apart (measured from the end of one to the start of the next).
 * @param {{ now?: () => number }} [opts]
 * @returns {(url: string, minMs: number, ctx: any, fn: () => Promise<any>) => Promise<any>}
 */
export function makeHostPacer({ now = Date.now } = {}) {
  /** @type {Map<string, Promise<void>>} */
  const tails = new Map();
  /** @type {Map<string, number>} */
  const lastEnd = new Map();
  return async function pace(url, minMs, ctx, fn) {
    let host = '';
    try { host = new URL(url).hostname.toLowerCase(); } catch { return fn(); }
    const prev = tails.get(host) ?? Promise.resolve();
    /** @type {() => void} */
    let release = () => {};
    const mine = new Promise((r) => { release = () => r(undefined); });
    tails.set(host, mine);
    await prev;
    try {
      const last = lastEnd.get(host);
      const wait = last === undefined ? 0 : last + minMs - now();
      if (wait > 0) await sleep(wait, ctx);
      return await fn();
    } finally {
      lastEnd.set(host, now());
      if (tails.get(host) === mine) tails.delete(host);
      release();
    }
  };
}

/** Process-wide pacer shared by every config-driven source and paced Workday entry. */
export const sharedHostPacer = makeHostPacer();

/**
 * A ctx whose fetchers go through `pace` (retries included, since the retry
 * helpers call ctx.fetch*).
 * @param {any} ctx @param {number} minMs @param {typeof sharedHostPacer} [pace]
 */
export function pacedCtx(ctx, minMs, pace = sharedHostPacer) {
  const out = { ...ctx };
  for (const m of ['fetchJson', 'fetchText', 'fetchResponse']) {
    if (typeof ctx?.[m] !== 'function') continue;
    out[m] = (url, opts) => pace(url, minMs, ctx, () => ctx[m](url, opts));
  }
  return out;
}

/** Clamp an entry's `min_host_interval_ms` (never below 1 s for these sources). */
export function hostIntervalMs(raw, floor = DEFAULT_HOST_INTERVAL_MS) {
  const n = Number(raw);
  if (!Number.isInteger(n)) return floor;
  return Math.min(Math.max(n, floor), MAX_HOST_INTERVAL_MS);
}

/** @param {number} ms @param {() => number} [now] */
export function createBudget(ms, now = Date.now) {
  const start = now();
  return { exceeded: () => now() - start >= ms, elapsed: () => now() - start };
}

/** Clamp a config `budget_ms`. */
export function budgetMs(raw) {
  const n = Number(raw);
  if (!Number.isInteger(n) || n <= 0) return DEFAULT_BUDGET_MS;
  return Math.min(n, MAX_BUDGET_MS);
}

/**
 * Throw a `robots_disallow` error when robots.txt does not permit `url`.
 * @param {string} url @param {(url: string) => Promise<{allowed: boolean, code: string, reason: string}>} gate
 */
export async function assertRobotsAllowed(url, gate) {
  const verdict = await gate(url);
  if (verdict?.allowed) return;
  const err = new Error(`robots_disallow: robots.txt ${verdict?.reason || 'does not permit'} (${verdict?.code || 'unknown'}); not fetching ${url}`);
  err.code = 'robots_disallow';
  err.robotsCode = verdict?.code;
  throw err;
}

/** Fetch options every config-driven request uses. */
export function requestOpts(extra = {}) {
  return { timeoutMs: SOURCE_TIMEOUT_MS, maxBytes: SOURCE_MAX_BYTES, ...extra, redirect: 'error' };
}

/** Normalise a config list of extra job hosts. */
export function allowHostsOf(cfg) {
  const raw = cfg?.allow_hosts;
  if (!Array.isArray(raw)) return [];
  return raw.filter((h) => typeof h === 'string' && /^[a-z0-9.-]+$/i.test(h) && h.includes('.')).map((h) => h.toLowerCase());
}

/**
 * Build one normalised job, or null when it has no usable title/url.
 * @param {{ title: unknown, url: string, location?: unknown, company?: unknown, postedAt?: number }} raw
 * @param {{ name?: string }} entry
 */
export function buildJob(raw, entry) {
  const title = sanitizeField(raw.title, TITLE_MAX);
  if (!title || !raw.url) return null;
  /** @type {{title: string, url: string, company: string, location: string, postedAt?: number}} */
  const job = {
    title,
    url: raw.url,
    company: sanitizeField(raw.company, COMPANY_MAX) || sanitizeField(entry?.name, COMPANY_MAX),
    location: sanitizeField(raw.location, LOCATION_MAX),
  };
  if (typeof raw.postedAt === 'number') job.postedAt = raw.postedAt;
  return job;
}
