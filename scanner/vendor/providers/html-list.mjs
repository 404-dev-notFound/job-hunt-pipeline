// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
/** @typedef {import('./_types.js').Provider} Provider */

// Generic server-rendered listing page. Target list: `tracked_companies:`
// (one employer or one recruitment agency per entry), explicit-only
// (`provider: html-list`). Built for careers pages and recruiter boards that
// render their job list in the HTML the server sends, with no ATS API:
//
//   - name: Example Recruiters
//     provider: html-list
//     careers_url: https://www.example.com/jobs/technology/uae
//     html_list:
//       item: li.views-row            # one element per posting (required)
//       title: .job-title a           # title text (default: a)
//       link: .job-title a            # element carrying the link (default: title)
//       link_attr: href               # default href
//       location: .job-location       # optional
//       date: .posted                 # optional; relative dates are ignored
//       company: .client              # optional; default the entry name
//       link_pattern: /job-detail/    # posting-link signal (empty vs broken)
//       empty_text: Found 0 jobs      # optional "no jobs" marker
//       urls: [...]                   # optional, max 5; default [careers_url]
//       pages: { param: page, start: 2 }   # or { template: https://.../page/{page} }; optional `max` lowers the page cap
//       allow_hosts: [ats.example.org]  # extra hosts a job link may point to
//       budget_ms: 180000             # per-source time budget (max 180000)
//       min_host_interval_ms: 1000    # per-host politeness (>= 1000)
//
// Selectors are the subset providers/_html-select.mjs supports (no new HTML
// dependency). JavaScript-rendered pages are out of scope: if the listing is
// filled in by the browser there is nothing here to read, and the entry stays
// disabled (`js_only_no_api`). Safety envelope (https-only public source,
// SSRF guard, no redirects, 15 s / 5 MB per request, per-source budget,
// per-host pacing, robots.txt, same-site job links, sanitised text) is in
// providers/_generic-source.mjs. robots.txt is read for every listing URL
// before it is fetched; a disallowed path is a `robots_disallow` error and the
// entry is skipped, never overridden.
//
// Empty vs broken (ADDING_A_PROVIDER.md §2): on a URL's first page, zero
// items is an empty board when `empty_text` is on the page, or when the page
// carries no `link_pattern` link at all; zero items on a page that does carry
// posting links means the item selector no longer matches (a markup change),
// and the provider throws instead of reporting an empty board forever.

import { robotsAllows } from '../../lib/robots.mjs';
import { fetchTextWithRetry } from './_http.mjs';
import { parseHtml, parseSelector, selectAll, selectOne, textOf, attrOf } from './_html-select.mjs';
import {
  assertSourceUrl, resolveJobUrl, requestOpts, allowHostsOf, buildJob, parseDateLoose, pacedCtx,
  sharedHostPacer, hostIntervalMs, createBudget, budgetMs, assertRobotsAllowed, MAX_JOBS_PER_SOURCE, MAX_PAGES_CAP,
} from './_generic-source.mjs';
import { markTruncated } from '../lib/board-truncation.mjs';

const ID = 'html-list';
const MAX_URLS = 5;
const MAX_CARDS_PER_PAGE = 1_000;
const RETRY_POLICY = { retries: 2 };

function configError(entry, why) {
  return Object.assign(new Error(`${ID}: ${entry?.name ?? '(unnamed)'}: ${why}`), { code: "invalid_config" });
}

function compile(entry, cfg, key, required = false) {
  const raw = cfg[key];
  if (raw === undefined || raw === null || raw === '') {
    if (required) throw configError(entry, `html_list.${key} is required`);
    return null;
  }
  if (typeof raw !== 'string') throw configError(entry, `html_list.${key} must be a selector string`);
  try { return parseSelector(raw); } catch (err) { throw configError(entry, /** @type {Error} */ (err).message); }
}

/**
 * Validate an entry's `html_list:` block. Throws (before any request) on a
 * config problem.
 * @param {any} entry
 */
export function resolveHtmlListConfig(entry) {
  const cfg = entry?.html_list && typeof entry.html_list === 'object' ? entry.html_list : null;
  if (!cfg) throw configError(entry, 'missing html_list: block');
  const rawUrls = Array.isArray(cfg.urls) && cfg.urls.length ? cfg.urls : [entry.careers_url];
  if (rawUrls.length > MAX_URLS) throw configError(entry, `html_list.urls holds at most ${MAX_URLS} URLs`);
  /** @type {URL[]} */
  const urls = [];
  for (const raw of rawUrls) {
    try { urls.push(assertSourceUrl(raw, 'listing URL')); } catch (err) { throw configError(entry, /** @type {Error} */ (err).message); }
  }
  const item = compile(entry, cfg, 'item', true);
  const title = compile(entry, cfg, 'title') ?? parseSelector('a');
  const pages = cfg.pages && typeof cfg.pages === 'object' ? cfg.pages : null;
  let paging = null;
  if (pages) {
    const max = Number.isInteger(pages.max) && pages.max > 0 ? Math.min(pages.max, MAX_PAGES_CAP) : MAX_PAGES_CAP;
    const start = Number.isInteger(pages.start) && pages.start >= 0 ? pages.start : 2;
    if (typeof pages.template === 'string') {
      if (!pages.template.includes('{page}')) throw configError(entry, 'html_list.pages.template must contain {page}');
      try { assertSourceUrl(pages.template.replace('{page}', String(start)), 'pages.template'); } catch (err) { throw configError(entry, /** @type {Error} */ (err).message); }
      paging = { template: pages.template, param: null, start, max };
    } else if (typeof pages.param === 'string' && /^[A-Za-z0-9_[\]-]+$/.test(pages.param)) {
      paging = { template: null, param: pages.param, start, max };
    } else {
      throw configError(entry, 'html_list.pages needs a `param` name or a `template` containing {page}');
    }
  }
  return {
    name: String(entry.name ?? ''),
    urls,
    item,
    title,
    link: compile(entry, cfg, 'link') ?? title,
    linkAttr: typeof cfg.link_attr === 'string' && /^[a-z-]+$/i.test(cfg.link_attr) ? cfg.link_attr : 'href',
    location: compile(entry, cfg, 'location'),
    date: compile(entry, cfg, 'date'),
    company: compile(entry, cfg, 'company'),
    linkPattern: typeof cfg.link_pattern === 'string' && cfg.link_pattern ? cfg.link_pattern : null,
    emptyText: typeof cfg.empty_text === 'string' && cfg.empty_text ? cfg.empty_text : null,
    paging,
    allowHosts: allowHostsOf(cfg),
    budgetMs: budgetMs(cfg.budget_ms),
    intervalMs: hostIntervalMs(cfg.min_host_interval_ms),
    // The URL the page was served from, for resolving relative links.
    base: urls[0].href,
  };
}

/** The link of a posting element: its own attribute, else a descendant or ancestor anchor's. */
function linkOf(el, attr) {
  if (!el) return '';
  const own = attrOf(el, attr);
  if (own) return own;
  const inner = selectOne(el, 'a[href]');
  if (inner) return attrOf(inner, 'href');
  let p = el.parent;
  while (p) { if (p.tag === 'a' && attrOf(p, 'href')) return attrOf(p, 'href'); p = p.parent; }
  return '';
}

/**
 * Parse one listing page. Pure: no network.
 * @param {string} html
 * @param {ReturnType<typeof resolveHtmlListConfig>} cfg
 * @param {string} [pageUrl] - URL the page came from (relative links resolve against it)
 */
export function parseListingPage(html, cfg, pageUrl = cfg.base) {
  const root = parseHtml(html);
  const items = [];
  // Scanner patch: at most 1000 cards (a listing page shows tens; nested unclosed cards would otherwise be quadratic).
  const allCards = selectAll(root, cfg.item);
  const cards = allCards.slice(0, MAX_CARDS_PER_PAGE);
  for (const card of cards) {
    const titleEl = selectOne(card, cfg.title);
    const linkEl = selectOne(card, cfg.link) ?? titleEl;
    const url = resolveJobUrl(linkOf(linkEl, cfg.linkAttr), { base: pageUrl, allowHosts: cfg.allowHosts });
    const job = buildJob({
      title: textOf(titleEl),
      url,
      location: cfg.location ? textOf(selectOne(card, cfg.location)) : '',
      company: cfg.company ? textOf(selectOne(card, cfg.company)) : '',
      postedAt: cfg.date ? parseDateLoose(textOf(selectOne(card, cfg.date))) : undefined,
    }, { name: cfg.name });
    if (job) items.push(job);
  }
  let hasPostingLinks = false;
  if (cfg.linkPattern) {
    hasPostingLinks = selectAll(root, 'a[href]').some((a) => attrOf(a, 'href').includes(cfg.linkPattern));
  }
  const emptyMarker = cfg.emptyText ? textOf(root, Infinity).includes(cfg.emptyText) : false;
  return { items, cardCount: allCards.length, hasPostingLinks, emptyMarker };
}

function pageUrlFor(cfg, base, page) {
  if (cfg.paging.template) return cfg.paging.template.replace('{page}', String(page));
  const u = new URL(base.href);
  u.searchParams.set(cfg.paging.param, String(page));
  return u.href;
}

/**
 * @param {{ robotsGate?: typeof robotsAllows, pacer?: typeof sharedHostPacer, now?: () => number }} [deps]
 * @returns {Provider}
 */
export function createHtmlListProvider({ robotsGate = robotsAllows, pacer = sharedHostPacer, now = Date.now } = {}) {
  return {
    id: ID,

    detect(entry) {
      if (entry?.provider !== ID) return null;
      const url = typeof entry.careers_url === 'string' ? entry.careers_url : '';
      return url ? { url } : null;
    },

    async fetch(entry, rawCtx) {
      const cfg = resolveHtmlListConfig(entry);
      // Scanner patch: ctx.maxPages is the source's page cap (contract max_pages), not a health-probe flag.
      const probing = false;
      const pageCap = Number.isInteger(rawCtx?.maxPages) && rawCtx.maxPages > 0 ? rawCtx.maxPages : Infinity;
      const ctx = pacedCtx(rawCtx, cfg.intervalMs, pacer);
      const budget = createBudget(cfg.budgetMs, now);
      const seen = new Set();
      /** @type {any[]} */
      const jobs = [];
      let stop = 'complete';
      const get = (url) => (probing ? ctx.fetchText(url, requestOpts()) : fetchTextWithRetry(ctx, url, requestOpts(), RETRY_POLICY));

      outer:
      for (const base of cfg.urls) {
        const maxPages = Math.min(pageCap, cfg.paging ? cfg.paging.max : 1);
        const seenInWalk = new Set(); // a second listing URL may start with postings the first one already gave
        for (let n = 0; n < maxPages; n++) {
          if (n > 0 || jobs.length > 0 || base !== cfg.urls[0]) {
            if (budget.exceeded()) { stop = 'budget'; break outer; }
          }
          const url = n === 0 ? base.href : pageUrlFor(cfg, base, cfg.paging.start + n - 1);
          await assertRobotsAllowed(url, robotsGate);
          let html;
          try {
            html = await get(url);
          } catch (err) {
            if (n === 0) throw err;
            if (/** @type {any} */ (err)?.status === 404) break; // past the last page
            console.error(`⚠️  ${ID}: ${cfg.name}: page ${n + 1} failed (${/** @type {Error} */ (err).message}); keeping ${jobs.length} postings`);
            stop = 'fetch-error';
            break outer;
          }
          const page = parseListingPage(html, cfg, url);
          if (page.items.length === 0) {
            if (n > 0) break;
            if (page.emptyMarker) continue outer;
            if (cfg.linkPattern && !page.hasPostingLinks) continue outer;
            throw new Error(`${ID}: ${cfg.name}: item selector matched no item on ${url} (${page.cardCount} cards, posting links ${page.hasPostingLinks ? 'present' : 'absent'}); the page markup changed or the config is wrong`);
          }
          if (page.cardCount > MAX_CARDS_PER_PAGE) stop = 'cap';
          const before = seenInWalk.size;
          for (const job of page.items) {
            seenInWalk.add(job.url);
            if (seen.has(job.url)) continue;
            seen.add(job.url);
            jobs.push(job);
            if (jobs.length >= MAX_JOBS_PER_SOURCE) { stop = 'cap'; break outer; }
          }
          if (seenInWalk.size === before) break; // the site served a page we already read
          if (cfg.paging && n === maxPages - 1 && !probing && maxPages > 1) stop = 'cap';
        }
      }
      if (stop !== 'complete') {
        if (stop === 'cap') console.error(`⚠️  ${ID}: ${cfg.name}: stopped at its page limit with ${jobs.length} postings; the board may have more`);
        if (stop === 'budget') console.error(`⚠️  ${ID}: ${cfg.name}: per-source time budget (${cfg.budgetMs} ms) spent; kept ${jobs.length} postings`);
        markTruncated(jobs, stop, { fetched: jobs.length });
      }
      return jobs;
    },
  };
}

/** @type {Provider} */
export default createHtmlListProvider();
