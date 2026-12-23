// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
/** @typedef {import('./_types.js').Provider} Provider */

// Y Combinator's public jobs pages, https://www.ycombinator.com/jobs/... No
// login and no key: every page is server-rendered and embeds its posting list
// as JSON in the `data-page` attribute of the page itself (an Inertia page
// prop), so reading it is the same as opening the page in a browser. The
// apply buttons on those pages lead to a login (account.ycombinator.com); this
// provider never follows or stores them. Explicit-only (`provider: yc-jobs`),
// listed under `job_boards:`:
//
//   - name: YC Jobs
//     provider: yc-jobs
//     careers_url: https://www.ycombinator.com/jobs
//     yc_jobs:
//       pages:                          # public listing paths, 1-12 (default below)
//         - /jobs/location/remote
//         - /jobs/role/software-engineer/remote
//         - /jobs/role/science/remote
//         - /jobs/location/dubai
//       budget_ms: 60000
//       min_host_interval_ms: 1000
//
// Each listing page shows at most 50 postings (the site's own cap; there is no
// server-side paging), so a page that returns 50 is reported as truncated and
// the default pages are the narrow ones (remote by role, Dubai) that stay under
// it. The complete YC inventory (workatastartup.com search) is client-side and
// needs a signed-in session, which this scanner never uses.
//
// Kept per posting: company, title, location text and the posting URL on
// ycombinator.com/companies/<slug>/jobs/<id>. The hiring-manager block, apply
// URLs, logos and every other field are ignored. Postings carry
// `locationPolicy: 'remote-region'` (lib/remote-region.mjs); the YC "visa"
// field "US citizen/visa only" is folded into the location text as
// "[US work authorization required]" so a bare "Remote" with that flag is read
// as US-only.
//
// Safety envelope (providers/_generic-source.mjs): host fixed to
// www.ycombinator.com, robots.txt gate, 15 s / 5 MB per request,
// redirect: 'error', SSRF-guarded transport, one request at a time per host at
// least 1 s apart, a 60 s budget.

import { robotsAllows } from '../../lib/robots.mjs';
import { fetchTextWithRetry } from './_http.mjs';
import { decodeEntities } from './_html-entities.mjs';
import { markTruncated } from '../lib/board-truncation.mjs';
import { REMOTE_REGION_POLICY } from '../lib/remote-region.mjs';
import {
  requestOpts, sanitizeField, pacedCtx, sharedHostPacer, hostIntervalMs, createBudget, budgetMs, assertRobotsAllowed,
  TITLE_MAX, LOCATION_MAX, COMPANY_MAX, MAX_JOBS_PER_SOURCE,
} from './_generic-source.mjs';

const ID = 'yc-jobs';
const ORIGIN = 'https://www.ycombinator.com';
const DEFAULT_PAGES = ['/jobs/location/remote', '/jobs/role/software-engineer/remote', '/jobs/role/science/remote', '/jobs/location/dubai'];
const MAX_PAGES = 12;
const PAGE_CAP = 50;
const RETRY_POLICY = { retries: 2 };
const PAGE_PATH_RE = /^\/jobs\/(?:role|location)\/[a-z0-9-]+(?:\/[a-z0-9-]+)?$/;
const JOB_PATH_RE = /^\/companies\/[a-z0-9-]+\/jobs\/[A-Za-z0-9-]+$/;
const US_ONLY_VISA = 'US citizen/visa only';
const US_AUTH_FLAG = '[US work authorization required]';

function configError(entry, why) {
  return new Error(`${ID}: ${entry?.name ?? '(unnamed)'}: ${why}`);
}

/** @param {any} entry */
export function resolveYcConfig(entry) {
  const cfg = entry?.yc_jobs && typeof entry.yc_jobs === 'object' ? entry.yc_jobs : {};
  if (entry?.careers_url !== undefined) {
    let u;
    try { u = new URL(String(entry.careers_url)); } catch { throw configError(entry, 'careers_url is not a valid URL'); }
    if (u.protocol !== 'https:' || u.hostname !== 'www.ycombinator.com' || u.username || u.password || u.port) {
      throw configError(entry, 'careers_url must be https://www.ycombinator.com/jobs');
    }
  }
  const pages = cfg.pages === undefined ? DEFAULT_PAGES : cfg.pages;
  if (!Array.isArray(pages) || pages.length < 1 || pages.length > MAX_PAGES) throw configError(entry, `yc_jobs.pages must list 1-${MAX_PAGES} paths`);
  for (const p of pages) {
    if (typeof p !== 'string' || !PAGE_PATH_RE.test(p)) throw configError(entry, `yc_jobs.pages entry ${JSON.stringify(p)} is not a /jobs/role/... or /jobs/location/... path`);
  }
  return {
    name: String(entry?.name ?? ''),
    pages: [...new Set(pages)],
    budgetMs: budgetMs(cfg.budget_ms),
    intervalMs: hostIntervalMs(cfg.min_host_interval_ms),
  };
}

/**
 * The location text of a posting: duplicate places collapsed, remote parts
 * first (so the cap never cuts the remote scope), the US work-authorization
 * flag appended when the posting is remote and "US citizen/visa only".
 * @param {unknown} raw @param {unknown} visa
 */
export function compactLocation(raw, visa) {
  if (typeof raw !== 'string' || !raw.trim()) return '';
  const segments = raw.split(/\s+\/\s+/).map((s) => sanitizeField(s, LOCATION_MAX)).filter(Boolean);
  const seen = new Set();
  /** @type {string[]} */ const remote = [];
  /** @type {string[]} */ const places = [];
  for (const s of segments) {
    const isRemote = /\bremote\b/i.test(s);
    const key = isRemote ? s.toLowerCase() : s.split(',')[0].trim().toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    (isRemote ? remote : places).push(s);
  }
  const flag = remote.length && visa === US_ONLY_VISA ? ` ${US_AUTH_FLAG}` : '';
  let body = sanitizeField(remote.join(' / '), LOCATION_MAX - flag.length);
  for (const p of places) {
    const next = body ? `${body} / ${p}` : p;
    if (next.length + flag.length > LOCATION_MAX) break;
    body = next;
  }
  return body + flag;
}

/** The Inertia page object embedded in a YC page, or a named error. @param {string} html */
function readPageProps(html) {
  const text = String(html ?? '');
  const m = /\sdata-page=(?:"([^"]*)"|'([^']*)')/.exec(text);
  if (!m) {
    if (/type\s*=\s*["']password["']/i.test(text) || /account\.ycombinator\.com\/(?:authenticate|login|sign)/i.test(text)) {
      throw new Error(`${ID}: the page asks for a login; not reading it`);
    }
    throw new Error(`${ID}: unexpected page layout (no embedded page data)`);
  }
  let page;
  try { page = JSON.parse(decodeEntities(m[1] ?? m[2] ?? '')); } catch { throw new Error(`${ID}: unexpected page layout (page data is not JSON)`); }
  if (!page || typeof page.component !== 'string' || !/^Waas.*Page$/.test(page.component) || !Array.isArray(page.props?.jobPostings)) {
    throw new Error(`${ID}: unexpected page layout (component ${JSON.stringify(page?.component)})`);
  }
  return page.props;
}

/**
 * Postings of one listing page. Pure: no network.
 * @param {string} html
 * @returns {{ items: any[], rawCount: number }}
 */
export function parseYcPage(html) {
  const props = readPageProps(html);
  const rows = props.jobPostings.slice(0, PAGE_CAP * 2);
  const items = [];
  for (const row of rows) {
    if (!row || typeof row !== 'object' || typeof row.url !== 'string' || !JOB_PATH_RE.test(row.url)) continue;
    const title = sanitizeField(row.title, TITLE_MAX);
    const location = compactLocation(row.location, row.visa);
    if (!title) continue;
    items.push({
      title,
      url: `${ORIGIN}${row.url}`,
      company: sanitizeField(row.companyName, COMPANY_MAX) || 'Y Combinator startup',
      location,
      locationPolicy: REMOTE_REGION_POLICY,
    });
  }
  return { items, rawCount: rows.length };
}

/**
 * @param {{ robotsGate?: typeof robotsAllows, pacer?: typeof sharedHostPacer, now?: () => number }} [deps]
 * @returns {Provider}
 */
export function createYcProvider({ robotsGate = robotsAllows, pacer = sharedHostPacer, now = Date.now } = {}) {
  return {
    id: ID,

    detect(entry) {
      return entry?.provider === ID ? { url: `${ORIGIN}/jobs` } : null;
    },

    async fetch(entry, rawCtx) {
      const cfg = resolveYcConfig(entry);
      // Scanner patch: ctx.maxPages is the source's page cap (contract max_pages), not a health-probe flag.
      const probing = false;
      const pageCap = Number.isInteger(rawCtx?.maxPages) && rawCtx.maxPages > 0 ? rawCtx.maxPages : Infinity;
      const ctx = pacedCtx(rawCtx, cfg.intervalMs, pacer);
      const budget = createBudget(cfg.budgetMs, now);
      const pages = cfg.pages.slice(0, pageCap);
      const seen = new Set();
      /** @type {any[]} */
      const jobs = [];
      let stop = 'complete';
      let capped = false;
      for (let n = 0; n < pages.length && stop === 'complete'; n++) {
        if (n > 0 && budget.exceeded()) { stop = 'budget'; break; }
        const url = `${ORIGIN}${pages[n]}`;
        await assertRobotsAllowed(url, robotsGate);
        let html;
        try {
          html = probing ? await ctx.fetchText(url, requestOpts()) : await fetchTextWithRetry(ctx, url, requestOpts(), RETRY_POLICY);
        } catch (err) {
          if (n === 0) throw err;
          console.error(`⚠️  ${ID}: ${cfg.name}: ${pages[n]} failed (${/** @type {Error} */ (err).message}); keeping ${jobs.length} postings`);
          stop = 'fetch-error';
          break;
        }
        const page = parseYcPage(html);
        for (const job of page.items) {
          if (seen.has(job.url)) continue;
          seen.add(job.url);
          jobs.push(job);
          if (jobs.length >= MAX_JOBS_PER_SOURCE) { stop = 'cap'; break; }
        }
        if (page.rawCount >= PAGE_CAP) capped = true;
      }
      if (stop !== 'complete') markTruncated(jobs, stop, { fetched: jobs.length });
      else if (capped) markTruncated(jobs, 'page-cap', { fetched: jobs.length });
      return jobs;
    },
  };
}

/** @type {Provider} */
export default createYcProvider();
