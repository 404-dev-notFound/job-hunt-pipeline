// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
/** @typedef {import('./_types.js').Provider} Provider */

// Generic public JSON endpoint. Target list: `tracked_companies:` (one employer
// or one recruitment agency per entry), explicit-only (`provider: json-api`).
// For careers sites whose page is JavaScript but whose own search API answers
// anonymous GET/POST requests with JSON:
//
//   - name: Example Staffing
//     provider: json-api
//     careers_url: https://www.example.com/en-ae/jobs
//     json_api:
//       url: https://www.example.com/api/jobs/search     # public https (required)
//       method: POST                                      # GET (default) or POST
//       body: { query: '', offset: 0, country: AE }       # POST JSON body template
//       headers: { accept-language: en }                  # only accept, accept-language, content-type, tz
//       list: results                                     # dot path to the array of postings ('' = root)
//       title: '{job.title}'                              # templates over one posting (required)
//       link: 'https://www.example.com/job/{job.slug}'    # required; a bare '{path}' may be relative;
//                                                         # a list of templates = fallbacks, first usable wins
//       location: '{city}, {country}'                     # optional
//       date: '{published_at}'                            # optional (ISO, RFC 822, epoch s/ms)
//       company: '{client}'                               # optional; default the entry name
//       base_url: https://www.example.com/                # resolves relative links (default careers_url)
//       total: pagination.total                           # optional dot path to the source's count
//       pages: { in: body, path: offset, start: 0, step: 50, size: 50 }   # or in: query; optional `max` lowers the page cap
//       #  cursor APIs: pages: { in: query, path: cursor, next: meta.next_cursor }   # `next`: dot path to the next token
//       allow_hosts: [ats.example.org]
//       budget_ms: 60000
//       min_host_interval_ms: 1000
//
// Templates insert values from the posting (`{a.b.0.c}`); inside a URL a
// value is percent-encoded, so a host-controlled slug cannot add a path or a
// query. The walk ends at the source's `total`, at an empty page, at a page
// that repeats, at a missing or repeated cursor or, when the source gives no
// total, at a short page. The page count never comes from the source alone:
// MAX_PAGES_CAP holds whatever `total` says. Safety envelope (public https source, SSRF guard, no
// redirects, 15 s / 5 MB per request, per-source budget, per-host pacing,
// robots.txt, same-site job links, sanitised text): providers/_generic-source.mjs.

import { robotsAllows } from '../../lib/robots.mjs';
import { fetchJsonWithRetry } from './_http.mjs';
import {
  assertSourceUrl, resolveJobUrl, requestOpts, allowHostsOf, buildJob, parseDateLoose, pacedCtx,
  sharedHostPacer, hostIntervalMs, createBudget, budgetMs, assertRobotsAllowed, getPath, renderTemplate,
  MAX_JOBS_PER_SOURCE, MAX_PAGES_CAP,
} from './_generic-source.mjs';
import { htmlToText } from './_html-to-text.mjs';
import { REMOTE_REGION_POLICY } from '../lib/remote-region.mjs';
import { markTruncated } from '../lib/board-truncation.mjs';

const ID = 'json-api';
const RETRY_POLICY = { retries: 2 };
const MAX_FUTURE_CLOSE_MS = 3 * 365 * 86_400_000;
const ALLOWED_HEADERS = new Set(['accept', 'accept-language', 'content-type', 'tz']); // scanner patch: Taleo answers 500 without `tz`
const FORBIDDEN_KEYS = new Set(['__proto__', 'prototype', 'constructor']);

function configError(entry, why) {
  return new Error(`${ID}: ${entry?.name ?? '(unnamed)'}: ${why}`);
}

function template(entry, cfg, key, required) {
  const v = cfg[key];
  if (v === undefined || v === null || v === '') {
    if (required) throw configError(entry, `json_api.${key} is required`);
    return null;
  }
  if (typeof v !== 'string') throw configError(entry, `json_api.${key} must be a template string`);
  return v;
}

function linkTemplates(entry, cfg) {
  const raw = cfg.link;
  const list = Array.isArray(raw) ? raw : [raw];
  if (!list.length || list.length > 3 || list.some((v) => typeof v !== 'string' || !v)) {
    throw configError(entry, 'json_api.link is required: a template string or a list of up to 3 templates');
  }
  return list;
}

/** @param {any} entry */
export function resolveJsonApiConfig(entry) {
  const cfg = entry?.json_api && typeof entry.json_api === 'object' ? entry.json_api : null;
  if (!cfg) throw configError(entry, 'missing json_api: block');
  let url;
  try { url = assertSourceUrl(cfg.url, 'json_api.url'); } catch (err) { throw configError(entry, /** @type {Error} */ (err).message); }
  const method = String(cfg.method ?? 'GET').toUpperCase();
  if (method !== 'GET' && method !== 'POST') throw configError(entry, 'json_api.method must be GET or POST');
  if (cfg.body !== undefined && (cfg.body === null || typeof cfg.body !== 'object')) throw configError(entry, 'json_api.body must be a mapping');
  /** @type {Record<string, string>} */
  const headers = { accept: 'application/json' };
  if (method === 'POST') headers['content-type'] = 'application/json';
  if (cfg.headers !== undefined) {
    if (!cfg.headers || typeof cfg.headers !== 'object') throw configError(entry, 'json_api.headers must be a mapping');
    for (const [k, v] of Object.entries(cfg.headers)) {
      const key = k.toLowerCase();
      if (!ALLOWED_HEADERS.has(key)) throw configError(entry, `json_api.headers: "${k}" is not allowed (only ${[...ALLOWED_HEADERS].join(', ')})`);
      if (typeof v !== 'string' || /[\r\n]/.test(v)) throw configError(entry, `json_api.headers.${k} must be a one-line string`);
      headers[key] = v;
    }
  }
  if (cfg.list !== undefined && typeof cfg.list !== 'string') throw configError(entry, 'json_api.list must be a dot path string');
  let baseUrl = url.href;
  for (const candidate of [cfg.base_url, entry.careers_url]) {
    if (!candidate) continue;
    try { baseUrl = assertSourceUrl(candidate, 'base_url').href; break; } catch { /* next */ }
  }
  let paging = null;
  if (cfg.pages !== undefined) {
    const p = cfg.pages;
    if (!p || typeof p !== 'object' || (p.in !== 'body' && p.in !== 'query') || typeof p.path !== 'string' || !p.path) {
      throw configError(entry, 'json_api.pages needs `in: body|query` and a `path`');
    }
    if (p.in === 'body' && method !== 'POST') throw configError(entry, 'json_api.pages.in: body needs method POST');
    const int = (v, d) => (Number.isInteger(v) && v >= 0 ? v : d);
    paging = {
      in: p.in, path: p.path, start: int(p.start, 0), step: Math.max(1, int(p.step, 1)), size: int(p.size, 0),
      hasMore: typeof p.has_more === 'string' && p.has_more ? p.has_more : null,
      next: typeof p.next === 'string' && p.next ? p.next : null,
      max: Math.min(Number.isInteger(p.max) && p.max > 0 ? p.max : MAX_PAGES_CAP, MAX_PAGES_CAP),
    };
  }
  return {
    name: String(entry.name ?? ''),
    url, method, headers, body: cfg.body ?? null, list: cfg.list ?? '',
    title: template(entry, cfg, 'title', true),
    link: linkTemplates(entry, cfg),
    applyLink: template(entry, cfg, "apply_link", false),
    closesField: typeof cfg.closes_field === "string" ? cfg.closes_field : null,
    location: template(entry, cfg, 'location', false),
    locationList: typeof cfg.location_list === 'string' ? cfg.location_list : null,
    locationItem: template(entry, cfg, 'location_item', false),
    descriptionField: typeof cfg.description_field === 'string' ? cfg.description_field : null,
    workplace: template(entry, cfg, 'workplace', false),
    remoteRegion: cfg.remote_region === true,
    date: template(entry, cfg, 'date', false),
    company: template(entry, cfg, 'company', false),
    total: typeof cfg.total === 'string' ? cfg.total : null,
    baseUrl, paging,
    allowHosts: allowHostsOf(cfg),
    budgetMs: budgetMs(cfg.budget_ms),
    intervalMs: hostIntervalMs(cfg.min_host_interval_ms),
  };
}

function setPath(obj, path, value) {
  const keys = path.split('.');
  let cur = obj;
  for (let k = 0; k < keys.length; k++) {
    const key = keys[k];
    if (key === '__proto__' || key === 'constructor' || key === 'prototype') throw new Error(`${ID}: unsafe pages.path "${path}"`);
    if (k === keys.length - 1) { cur[key] = value; return; }
    if (!cur[key] || typeof cur[key] !== 'object') cur[key] = {};
    cur = cur[key];
  }
}

/** The paging value of request `n`, or null when the request carries none (no paging, or the first cursor page). */
function pagingValue(cfg, n, rawSeen, cursor) {
  if (!cfg.paging) return null;
  const { start, step, size, next } = cfg.paging;
  if (next) return cursor;
  // An offset follows the rows received: a source that serves smaller pages than asked must not have rows skipped.
  return size > 1 && step === size ? start + rawSeen : start + n * step;
}

function requestFor(cfg, value) {
  const url = new URL(cfg.url.href);
  let body = cfg.body ? JSON.parse(JSON.stringify(cfg.body)) : null;
  if (cfg.paging?.in === 'query' && value !== null) url.searchParams.set(cfg.paging.path, String(value));
  if (cfg.paging?.in === 'body' && value !== null) { body = body ?? {}; setPath(body, cfg.paging.path, value); }
  const opts = requestOpts({ method: cfg.method, headers: { ...cfg.headers } });
  if (cfg.method === 'POST') opts.body = JSON.stringify(body ?? {});
  return { url: url.href, opts };
}

/** Map one response to rows. Throws on an undocumented envelope. */
export function parseJsonApiPage(json, cfg) {
  const rows = getPath(json, cfg.list);
  if (!Array.isArray(rows)) {
    const got = json && typeof json === 'object' ? Object.keys(json).join(', ') : typeof json;
    throw new Error(`${ID}: ${cfg.name}: expected an array at "${cfg.list || '(root)'}", got: [${got}]`);
  }
  const items = [];
  for (const row of rows) {
    if (!row || typeof row !== 'object') continue;
    let url = '';
    for (const tpl of cfg.link) {
      url = resolveJobUrl(renderTemplate(tpl, row, { url: true }), { base: cfg.baseUrl, allowHosts: cfg.allowHosts });
      if (url) break;
    }
    const places = cfg.locationList ? getPath(row, cfg.locationList) : null;
    const locations = Array.isArray(places) ? places.slice(0, 100).map((place) =>
      cfg.locationItem ? renderTemplate(cfg.locationItem, place) : typeof place === 'string' ? place : '').filter(Boolean) : [];
    const location = locations.length ? locations.join(', ') : cfg.location ? renderTemplate(cfg.location, row) : '';
    const job = buildJob({
      title: renderTemplate(cfg.title, row),
      url,
      location,
      company: cfg.company ? renderTemplate(cfg.company, row) : '',
      postedAt: cfg.date ? parseDateLoose(getPath(row, cfg.date.replace(/^\{|\}$/g, '')) ?? renderTemplate(cfg.date, row)) : undefined,
    }, { name: cfg.name });
    if (job) {
      const content = cfg.descriptionField ? getPath(row, cfg.descriptionField) : null;
      const mode = cfg.workplace ? renderTemplate(cfg.workplace, row) : '';
      const applyUrl = cfg.applyLink ? resolveJobUrl(renderTemplate(cfg.applyLink, row, { url: true }),
        { base: cfg.baseUrl, allowHosts: cfg.allowHosts }) : "";
      const closesAt = cfg.closesField ? parseDateLoose(getPath(row, cfg.closesField), MAX_FUTURE_CLOSE_MS) : undefined;
      items.push({ ...job, ...(locations.length ? { locations } : {}),
        ...(applyUrl ? { applyUrl } : {}), ...(closesAt ? { closesAt } : {}),
        ...(typeof content === 'string' ? { description: htmlToText(content.slice(0, 60_000)) } : {}),
        ...(mode ? { workplaceType: mode } : {}),
        ...(cfg.remoteRegion && mode === 'remote' ? { locationPolicy: REMOTE_REGION_POLICY } : {}) });
    }
  }
  const totalRaw = cfg.total ? Number(getPath(json, cfg.total)) : NaN;
  const nextRaw = cfg.paging?.next ? getPath(json, cfg.paging.next) : null;
  const next = (typeof nextRaw === 'string' && nextRaw.length <= 2048) || typeof nextRaw === 'number' ? nextRaw : '';
  return { items, rawCount: rows.length, total: Number.isFinite(totalRaw) && totalRaw > 0 ? totalRaw : null, next };
}

/**
 * @param {{ robotsGate?: typeof robotsAllows, pacer?: typeof sharedHostPacer, now?: () => number }} [deps]
 * @returns {Provider}
 */
export function createJsonApiProvider({ robotsGate = robotsAllows, pacer = sharedHostPacer, now = Date.now } = {}) {
  return {
    id: ID,

    detect(entry) {
      if (entry?.provider !== ID) return null;
      const url = typeof entry?.json_api?.url === 'string' ? entry.json_api.url : '';
      return url ? { url } : null;
    },

    async fetch(entry, rawCtx) {
      const cfg = resolveJsonApiConfig(entry);
      // Scanner patch: ctx.maxPages is the source's page cap (contract max_pages), not a health-probe flag.
      const probing = false;
      const pageCap = Number.isInteger(rawCtx?.maxPages) && rawCtx.maxPages > 0 ? rawCtx.maxPages : Infinity;
      const ctx = pacedCtx(rawCtx, cfg.intervalMs, pacer);
      const budget = createBudget(cfg.budgetMs, now);
      await assertRobotsAllowed(cfg.url.href, robotsGate);
      const maxPages = Math.min(pageCap, cfg.paging ? cfg.paging.max : 1);
      const seen = new Set();
      /** @type {any[]} */
      const jobs = [];
      let stop = 'complete';
      let rawSeen = 0;
      let cursor = null;
      const cursors = new Set();
      for (let n = 0; n < maxPages; n++) {
        if (n > 0 && budget.exceeded()) { stop = 'budget'; break; }
        const requested = pagingValue(cfg, n, rawSeen, cursor);
        const { url, opts } = requestFor(cfg, requested);
        let json;
        try {
          json = probing ? await ctx.fetchJson(url, opts) : await fetchJsonWithRetry(ctx, url, opts, RETRY_POLICY);
        } catch (err) {
          if (n === 0) throw err;
          console.error(`⚠️  ${ID}: ${cfg.name}: page ${n + 1} failed (${/** @type {Error} */ (err).message}); keeping ${jobs.length} postings`);
          stop = 'fetch-error';
          break;
        }
        const page = parseJsonApiPage(json, cfg);
        rawSeen += page.rawCount;
        let fresh = 0;
        for (const job of page.items) {
          if (seen.has(job.url)) continue;
          seen.add(job.url);
          jobs.push(job);
          fresh++;
          if (jobs.length >= MAX_JOBS_PER_SOURCE) { stop = 'cap'; break; }
        }
        if (stop === 'cap') break;
        if (!cfg.paging || page.rawCount === 0) break;
        if (cfg.paging.hasMore && getPath(json, cfg.paging.hasMore) === false) break;
        if (fresh === 0 && page.items.length > 0) { // the source ignored the page parameter, or is past its end
          if (page.total !== null || cfg.paging.next || cfg.paging.hasMore) stop = 'page-repeat';
          const returned = getPath(json, 'pagingData.pageNo');
          const numeric = (v) => Number.isSafeInteger(v) ? v : 'unknown';
          console.error(`json-api repeated page requested=${numeric(requested)} returned=${numeric(returned)} unique=${seen.size}`);
          break;
        }
        if (page.total !== null && rawSeen >= page.total && !cfg.paging.hasMore) break;
        if (cfg.paging.next) {
          if (page.next === '') break;
          if (cursors.has(page.next)) { stop = 'page-repeat'; break; }
          cursors.add(page.next);
          cursor = page.next;
        } else if (page.total === null && cfg.paging.size && page.rawCount < cfg.paging.size) {
          break;
        }
        if (n === maxPages - 1 && !probing) stop = 'cap';
      }
      if (stop !== 'complete') {
        if (stop === 'cap') console.error(`⚠️  ${ID}: ${cfg.name}: stopped at its limit of ${maxPages} pages with ${jobs.length} postings; the board may have more`);
        if (stop === 'budget') console.error(`⚠️  ${ID}: ${cfg.name}: per-source time budget (${cfg.budgetMs} ms) spent; kept ${jobs.length} postings`);
        markTruncated(jobs, stop, { fetched: jobs.length });
      }
      return jobs;
    },
  };
}

/** @type {Provider} */
export default createJsonApiProvider();
