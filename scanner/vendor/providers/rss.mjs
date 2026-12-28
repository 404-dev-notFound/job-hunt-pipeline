// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
/** @typedef {import('./_types.js').Provider} Provider */

// Generic RSS 2.0 / Atom job feed. Target list: `tracked_companies:` (one
// employer or recruitment agency per entry), explicit-only (`provider: rss`).
// For sites that publish their open roles as a feed (WordPress job feeds,
// careers blogs). A WP Job Manager board has its own provider
// (providers/wp-job-manager.mjs); use this one for other feeds:
//
//   - name: Example Recruiters
//     provider: rss
//     careers_url: https://www.example.com/careers/
//     rss:
//       url: https://www.example.com/careers/feed/   # default careers_url
//       location_regex: 'Location:\s*([A-Za-z ,]+)'  # optional, over the item text
//       pages: { param: paged, start: 2 }     # optional; `max` lowers the page cap
//       allow_hosts: [ats.example.org]
//       budget_ms: 60000
//       min_host_interval_ms: 1000
//
// Each item gives title, link (RSS <link>, Atom <link href>), a date
// (pubDate / published / updated / dc:date) and a location when the feed has
// a field for it (<job_listing:location>, <location>, <job:location>), else
// the first capture of `location_regex` over the item's description. The
// feed is flat XML, so a tag extractor is enough; entities go through the
// shared decoder. Safety envelope: providers/_generic-source.mjs.

import { robotsAllows } from '../../lib/robots.mjs';
import { fetchTextWithRetry } from './_http.mjs';
import { decodeEntities } from './_html-entities.mjs';
import { stripTags, firstElement, elementBlocks, unwrapCdata, asciiLower } from '../../lib/safe-html.mjs';
import { htmlToText } from './_html-to-text.mjs';
import {
  assertSourceUrl, resolveJobUrl, requestOpts, allowHostsOf, buildJob, parseDateLoose, pacedCtx,
  sharedHostPacer, hostIntervalMs, createBudget, budgetMs, assertRobotsAllowed, MAX_JOBS_PER_SOURCE, MAX_PAGES_CAP,
} from './_generic-source.mjs';
import { REMOTE_REGION_POLICY } from '../lib/remote-region.mjs';
import { markTruncated } from '../lib/board-truncation.mjs';

const ID = 'rss';
const RETRY_POLICY = { retries: 2 };
const MAX_ITEMS_PER_PAGE = 2_000;

function configError(entry, why) {
  return new Error(`${ID}: ${entry?.name ?? '(unnamed)'}: ${why}`);
}

/** @param {any} entry */
export function resolveRssConfig(entry) {
  const cfg = entry?.rss && typeof entry.rss === 'object' ? entry.rss : {};
  let url;
  try { url = assertSourceUrl(cfg.url ?? entry?.careers_url, 'feed URL'); } catch (err) { throw configError(entry, /** @type {Error} */ (err).message); }
  let locationRe = null;
  if (cfg.location_regex !== undefined) {
    if (typeof cfg.location_regex !== 'string' || cfg.location_regex.length > 200) throw configError(entry, 'rss.location_regex must be a short regex string');
    try { locationRe = new RegExp(cfg.location_regex, 'i'); } catch (err) { throw configError(entry, `rss.location_regex is not a valid regex (${/** @type {Error} */ (err).message})`); }
  }
  let paging = null;
  if (cfg.pages !== undefined) {
    const p = cfg.pages;
    if (!p || typeof p !== 'object' || typeof p.param !== 'string' || !/^[A-Za-z0-9_-]+$/.test(p.param)) throw configError(entry, 'rss.pages needs a `param` name');
    paging = {
      param: p.param,
      start: Number.isInteger(p.start) && p.start >= 0 ? p.start : 2,
      max: Math.min(Number.isInteger(p.max) && p.max > 0 ? p.max : MAX_PAGES_CAP, MAX_PAGES_CAP),
    };
  }
  return {
    name: String(entry?.name ?? ''), url, locationRe, paging,
    companyFromTitle: cfg.company_from_title === 'prefix' || cfg.company_from_title === 'suffix' ? cfg.company_from_title : null,
    companyFromSummary: cfg.company_from_summary === true,
    companyTag: typeof cfg.company_tag === 'string' ? cfg.company_tag : null,
    locationTag: typeof cfg.location_tag === 'string' ? cfg.location_tag : null,
    defaultLocation: typeof cfg.default_location === 'string' ? cfg.default_location : '',
    includeDescription: cfg.include_description === true,
    remoteRegion: cfg.remote_region === true,
    allowHosts: allowHostsOf(cfg), budgetMs: budgetMs(cfg.budget_ms), intervalMs: hostIntervalMs(cfg.min_host_interval_ms),
  };
}

function unwrap(inner) {
  return unwrapCdata(inner);
}

/** Text of a title-like field: CDATA unwrapped, entities decoded (twice for escaped HTML), tags stripped. */
function fieldText(inner, escapedHtml = false) {
  let s = decodeEntities(unwrap(inner));
  if (escapedHtml || /&(?:[a-z]+|#\d+|#x[0-9a-f]+);/i.test(s)) s = decodeEntities(s);
  return stripTags(s);
}

// Scanner patch: linear element lookup (lib/safe-html.mjs); the upstream regexes rescanned the item from every opener.
function tag(block, name) {
  const el = firstElement(block, name);
  return el ? { attrs: el.attrs, inner: el.inner } : null;
}

/** Attribute text of every `<link ...>` opener in an Atom entry (self-closing or not). Linear. */
function linkOpeners(block) {
  const lower = asciiLower(block);
  const out = [];
  let from = 0;
  while (out.length < 50) {
    const lt = lower.indexOf('<link', from);
    if (lt === -1) break;
    from = lt + 5;
    if (/[a-z0-9_]/.test(lower[lt + 5] ?? '')) continue;
    const gt = block.indexOf('>', lt);
    if (gt === -1) break;
    out.push(block.slice(lt + 5, gt).replace(/\/$/, ''));
    from = gt + 1;
  }
  return out;
}

function linkOf(block, atom) {
  if (atom) {
    const links = linkOpeners(block);
    const pick = links.find((a) => /rel\s*=\s*["']alternate["']/i.test(a)) ?? links.find((a) => !/rel\s*=/i.test(a)) ?? links[0];
    const href = pick ? /href\s*=\s*"([^"]*)"|href\s*=\s*'([^']*)'/i.exec(pick) : null;
    return href ? decodeEntities(href[1] ?? href[2] ?? '') : '';
  }
  const t = tag(block, 'link');
  return t ? decodeEntities(unwrap(t.inner)).trim() : '';
}

/** An Atom feed: a `<feed ...>` opener naming the Atom namespace, or a `<feed>` and an `<entry>` anywhere. Linear. */
function looksLikeAtom(text) {
  const lower = asciiLower(text);
  const hasWord = (name) => { for (let at = lower.indexOf(name); at !== -1; at = lower.indexOf(name, at + 1)) if (!/[a-z0-9_]/.test(lower[at + name.length] ?? '')) return at; return -1; };
  const feed = hasWord('<feed');
  if (feed === -1) return false;
  const gt = lower.indexOf('>', feed);
  if (gt !== -1 && /xmlns\s*=\s*["']http:\/\/www\.w3\.org\/2005\/atom/.test(lower.slice(feed, Math.min(gt, feed + 2048)))) return true;
  return hasWord('<entry') !== -1;
}

/**
 * Parse one feed document. Pure: no network.
 * @param {string} xml @param {ReturnType<typeof resolveRssConfig>} cfg
 */
export function parseFeed(xml, cfg) {
  const text = String(xml ?? '');
  const isRss = /<rss\b|<rdf:RDF\b|<channel\b/i.test(text);
  const isAtom = looksLikeAtom(text);
  if (!isRss && !isAtom) throw new Error(`${ID}: ${cfg.name}: response is not an RSS or Atom feed`);
  const blocks = elementBlocks(text, isAtom && !isRss ? 'entry' : 'item', { limit: MAX_ITEMS_PER_PAGE });
  const atom = isAtom && !isRss;
  const items = [];
  for (const block of blocks) {
    const t = tag(block, 'title');
    let title = t ? fieldText(t.inner, /type\s*=\s*["']html["']/i.test(t.attrs)) : '';
    const url = resolveJobUrl(linkOf(block, atom), { base: cfg.url.href, allowHosts: cfg.allowHosts });
    const companyTag = cfg.companyTag ? tag(block, cfg.companyTag) : null;
    let company = companyTag ? fieldText(companyTag.inner) : '';
    const separator = cfg.companyFromTitle === 'prefix' ? ': ' : ' at ';
    const split = cfg.companyFromTitle === 'prefix' ? title.indexOf(separator) : title.lastIndexOf(separator);
    if (cfg.companyFromTitle && split > 0 && split + separator.length < title.length) {
      const before = title.slice(0, split), after = title.slice(split + separator.length);
      [title, company] = cfg.companyFromTitle === 'prefix' ? [after, before] : [before, after];
    }
    let location = '';
    for (const name of [cfg.locationTag, 'job_listing:location', 'job:location', 'location'].filter(Boolean)) {
      const l = tag(block, String(name));
      if (l) { location = fieldText(l.inner); break; }
    }
    if (!location && cfg.locationRe) {
      const body = ['content:encoded', 'description', 'summary', 'content'].map((n) => tag(block, n)).filter(Boolean)
        .map((x) => htmlToText(decodeEntities(unwrap(/** @type {any} */ (x).inner)))).join(' | ');
      const m = cfg.locationRe.exec(body);
      if (m) location = (m[1] ?? m[0]).trim();
    }
    let postedAt;
    for (const name of ['pubDate', 'published', 'dc:date', 'updated']) {
      const d = tag(block, name);
      if (d) { postedAt = parseDateLoose(fieldText(d.inner).trim()); if (postedAt !== undefined) break; }
    }
    const description = cfg.includeDescription
      ? ['content:encoded', 'description', 'summary', 'content'].map((name) => tag(block, name)).find(Boolean)
      : null;
    const html = description ? decodeEntities(unwrap(description.inner)).slice(0, 60_000) : '';
    if (!company && html && cfg.companyFromSummary) {
      const firstParagraph = firstElement(html, 'p');
      const label = firstParagraph ? firstElement(firstParagraph.inner, 'strong') : null;
      if (label) company = fieldText(label.inner);
    }
    const locationText = location || cfg.defaultLocation;
    const job = buildJob({ title, url, company, location: locationText, postedAt }, { name: cfg.name });
    if (job) {
      items.push({ ...job,
        ...(html ? { description: htmlToText(html) } : {}),
        ...(cfg.remoteRegion ? { locationPolicy: REMOTE_REGION_POLICY, workplaceType: 'remote' } : {}) });
    }
  }
  return { items, rawCount: blocks.length };
}

/**
 * @param {{ robotsGate?: typeof robotsAllows, pacer?: any, now?: () => number }} [deps]
 * @returns {Provider}
 */
export function createRssProvider({ robotsGate = robotsAllows, pacer = sharedHostPacer, now = Date.now } = {}) {
  return {
    id: ID,

    detect(entry) {
      if (entry?.provider !== ID) return null;
      const url = typeof entry?.rss?.url === 'string' ? entry.rss.url : (typeof entry.careers_url === 'string' ? entry.careers_url : '');
      return url ? { url } : null;
    },

    async fetch(entry, rawCtx) {
      const cfg = resolveRssConfig(entry);
      // Scanner patch: ctx.maxPages is the source's page cap (contract max_pages), not a health-probe flag.
      const probing = false;
      const pageCap = Number.isInteger(rawCtx?.maxPages) && rawCtx.maxPages > 0 ? rawCtx.maxPages : Infinity;
      const ctx = pacedCtx(rawCtx, cfg.intervalMs, pacer);
      const budget = createBudget(cfg.budgetMs, now);
      const maxPages = Math.min(pageCap, cfg.paging ? cfg.paging.max : 1);
      const seen = new Set();
      /** @type {any[]} */
      const jobs = [];
      let stop = 'complete';
      for (let n = 0; n < maxPages; n++) {
        if (n > 0 && budget.exceeded()) { stop = 'budget'; break; }
        const u = new URL(cfg.url.href);
        if (n > 0) u.searchParams.set(/** @type {any} */ (cfg.paging).param, String(/** @type {any} */ (cfg.paging).start + n - 1));
        await assertRobotsAllowed(u.href, robotsGate);
        let xml;
        try {
          xml = probing ? await ctx.fetchText(u.href, requestOpts()) : await fetchTextWithRetry(ctx, u.href, requestOpts(), RETRY_POLICY);
        } catch (err) {
          if (n === 0) throw err;
          if (/** @type {any} */ (err)?.status === 404) break;
          console.error(`⚠️  ${ID}: ${cfg.name}: page ${n + 1} failed (${/** @type {Error} */ (err).message}); keeping ${jobs.length} postings`);
          stop = 'fetch-error';
          break;
        }
        const page = parseFeed(xml, cfg);
        let fresh = 0;
        for (const job of page.items) {
          if (seen.has(job.url)) continue;
          seen.add(job.url);
          jobs.push(job);
          fresh++;
          if (jobs.length >= MAX_JOBS_PER_SOURCE) { stop = 'cap'; break; }
        }
        if (stop === 'cap' || page.rawCount === 0 || fresh === 0) break;
        if (cfg.paging && n === maxPages - 1 && !probing) stop = 'cap';
      }
      if (stop !== 'complete') markTruncated(jobs, stop, { fetched: jobs.length });
      return jobs;
    },
  };
}

/** @type {Provider} */
export default createRssProvider();
