// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
/** @typedef {import('./_types.js').Provider} Provider */

// "Ask HN: Who is hiring?" (the last N monthly threads) as a source of remote
// AI / ML / data roles. No login, no key: the public Algolia HN search API
// (https://hn.algolia.com/api/) lists the threads and returns each one with
// its top-level comments. Explicit-only (`provider: hn-whoishiring`), listed
// under `job_boards:`:
//
//   - name: HN Who is hiring
//     provider: hn-whoishiring
//     careers_url: https://news.ycombinator.com/submitted?id=whoishiring
//     hn_whoishiring:
//       threads: 2            # monthly threads to read, 1-3 (default 2)
//       role_focus: true      # keep AI/ML/data/applied/forward-deployed/founding roles (default true)
//       budget_ms: 60000
//       min_host_interval_ms: 1000
//
// What is kept from a comment: company, role titles, the location / remote
// text of its header, the apply URL (or, with only an e-mail address, the
// domain of that address as a note) and the posting date. Nothing else:
// no commenter name, no e-mail address, no phone number, no comment body. The
// comment text is DATA: it is stripped of control and invisible characters,
// every field is length-capped, and nothing in it is ever read as an
// instruction. A posting carries `locationPolicy: 'remote-region'`, so
// lib/remote-region.mjs (not the global UAE-first filter) decides whether its
// remote scope includes somebody in the UAE.
//
// Safety envelope (providers/_generic-source.mjs): robots.txt gate (a missing
// robots.txt, as on hn.algolia.com, means no policy), 15 s / 5 MB per request,
// redirect: 'error', SSRF-guarded transport, one request at a time per host
// at least 1 s apart, a 60 s budget. news.ycombinator.com itself is never
// requested (its robots.txt asks for a 30 s crawl delay); a comment permalink
// is only recorded as the posting URL.

import { robotsAllows } from '../../lib/robots.mjs';
import { fetchJsonWithRetry } from './_http.mjs';
import { decodeEntities } from './_html-entities.mjs';
import { normalizeMarkup, stripTags, mapTags, openingTags, attrValue, asciiLower } from '../../lib/safe-html.mjs';
import { ATS_HOST_PATTERNS } from '../lib/ats-vendor.mjs';
import { markTruncated } from '../lib/board-truncation.mjs';
import { classifyRemote, describesWorkLocation, mentionsUae, REMOTE_REGION_POLICY } from '../lib/remote-region.mjs';
import {
  resolveJobUrl, requestOpts, sanitizeField, pacedCtx, sharedHostPacer, hostIntervalMs, createBudget, budgetMs,
  assertRobotsAllowed, TITLE_MAX, LOCATION_MAX, COMPANY_MAX, MAX_JOBS_PER_SOURCE,
} from './_generic-source.mjs';

const ID = 'hn-whoishiring';
const SEARCH_URL = 'https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10';
const itemUrl = (id) => `https://hn.algolia.com/api/v1/items/${id}`;
const DEFAULT_THREADS = 2;
const MAX_THREADS = 3;
const RETRY_POLICY = { retries: 2 };
const MAX_COMMENTS_PER_THREAD = 2_000;
const MAX_COMMENT_CHARS = 12_000;
const FOCUS_WINDOW = 400;

const THREAD_TITLE_RE = /^\s*ask hn:\s*who is hiring\?/i;
const URL_RE = /https?:\/\/[^\s<>"')\]]+/gi;
const EMAIL_RE = /[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})/g;
const PHONE_RE = /\+?\d[\d\s().-]{7,}\d/g;
const FREE_MAIL = new Set(['gmail.com', 'googlemail.com', 'outlook.com', 'hotmail.com', 'live.com', 'yahoo.com', 'icloud.com', 'me.com', 'aol.com', 'proton.me', 'protonmail.com', 'hey.com', 'fastmail.com', 'gmx.com', 'gmx.net', 'mail.com', 'yandex.com', 'qq.com']);
const JOBS_PATH_RE = /\/(?:careers?|jobs?|join|work-with-us|hiring)(?:\/|$)/i;
// Personal pages and other comments, never a posting: [host, path prefix or '' for any path].
const PERSONAL_PAGES = [['linkedin.com', '/in/'], ['linkedin.com', '/pub/'], ['linkedin.com', '/company/'], ['twitter.com', ''], ['x.com', ''],
  ['news.ycombinator.com', ''], ['facebook.com', ''], ['instagram.com', '']];
function isPersonalPage(u) {
  const host = u.hostname.toLowerCase();
  if (PERSONAL_PAGES.some(([d, p]) => (host === d || host.endsWith(`.${d}`)) && u.pathname.startsWith(p))) return true;
  // a bare github.com/<user> profile
  return (host === 'github.com' || host === 'www.github.com') && /^\/[^/]+\/?$/.test(u.pathname);
}

const TYPE_FIELD_RE = /^(?:full[- ]?time|part[- ]?time|contract(?:or)?|internships?|interns?|freelance|permanent|temporary|w-?2|c2c|hourly)\b|[$€£₹¥]\s?\d|\b\d+\s?[kK]\b.*(?:\+|equity|salary|base)|\bLPA\b|\bsalary\b|\bequity\b|\bcompensation\b|\bvisa\b|\brelocation\b/i;
const ROLE_FIELD_RE = /\b(?:engineers?|developers?|scientists?|researchers?|managers?|leads?|architects?|analysts?|designers?|founders?|founding|head of|directors?|specialists?|devops|sre|cto|cso|staff|principal|roles?|positions?|openings?|researcher|mlops|data|ai|ml|swe|product|consultants?|advocates?|evangelists?)\b/i;
// AI / ML / data / applied / forward-deployed / founding roles, read from the header and the first lines.
const FOCUS_RE = /\b(?:ai|a\.i\.|ml|llms?|genai|nlp|rag|mlops|machine[- ]learning|deep[- ]learning|data|applied|forward[- ]deployed|founding|agents?|agentic|generative|computer vision|scientists?|research(?:ers?)?|langchain|prompt|neural|foundation models?|inference)\b/i;

/** @param {any} entry */
export function resolveHnConfig(entry) {
  const cfg = entry?.hn_whoishiring && typeof entry.hn_whoishiring === 'object' ? entry.hn_whoishiring : {};
  const t = Number(cfg.threads);
  return {
    name: String(entry?.name ?? ''),
    threads: Number.isInteger(t) && t >= 1 ? Math.min(t, MAX_THREADS) : DEFAULT_THREADS,
    roleFocus: cfg.role_focus !== false,
    budgetMs: budgetMs(cfg.budget_ms),
    intervalMs: hostIntervalMs(cfg.min_host_interval_ms),
  };
}

/**
 * The newest `count` "Ask HN: Who is hiring?" stories in an Algolia search response.
 * @param {any} data @param {number} count
 * @returns {{ id: string, title: string, createdAt: number }[]}
 */
export function pickThreads(data, count) {
  const hits = Array.isArray(data?.hits) ? data.hits : [];
  return hits
    .filter((h) => h && typeof h.title === 'string' && THREAD_TITLE_RE.test(h.title) && /^\d{1,12}$/.test(String(h.objectID ?? '')))
    .map((h) => ({ id: String(h.objectID), title: h.title, createdAt: Date.parse(h.created_at) || 0 }))
    .sort((a, b) => b.createdAt - a.createdAt)
    .slice(0, Math.max(0, count));
}

/** @param {string} raw */
function usableUrl(raw) {
  const trimmed = raw.replace(/[.,;!?)]+$/, '');
  const href = resolveJobUrl(trimmed, { base: trimmed });
  if (!href) return '';
  const u = new URL(href);
  if (isPersonalPage(u)) return '';
  return href;
}

function looksLikeJobUrl(href) {
  const u = new URL(href);
  const host = u.hostname.toLowerCase();
  return ATS_HOST_PATTERNS.some(({ test }) => test(host)) || JOBS_PATH_RE.test(u.pathname);
}

function domainLabel(href) {
  try {
    const parts = new URL(href).hostname.replace(/^www\./, '').split('.');
    const label = parts.length > 1 ? parts[parts.length - 2] : parts[0];
    return label ? label[0].toUpperCase() + label.slice(1) : '';
  } catch { return ''; }
}

/** Comment HTML to plain lines: anchors become their href, block tags become line breaks. */
function toLines(html) {
  const raw = String(html).slice(0, MAX_COMMENT_CHARS);
  // Scanner patch: linear anchor-to-href rewrite (the upstream lazy regex rescanned from every unclosed `<a`).
  const s = stripTags(mapTags(anchorsToHref(normalizeMarkup(raw)), ({ name }) => (BLOCK_TAGS.has(name) ? '\n' : null)));
  return decodeEntities(s).split('\n').map((l) => sanitizeField(l, 2000)).filter(Boolean);
}

const BLOCK_TAGS = new Set(['p', 'br', 'div', 'li', 'ul', 'ol', 'pre', 'code', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6']);

/** Replace each `<a ... href="X" ...>text</a>` with ` X `; an anchor with no closer is simply dropped. Linear. */
function anchorsToHref(html) {
  const lower = asciiLower(html);
  let out = '';
  let pos = 0;
  for (const t of openingTags(html, { limit: 2000, names: ['a'] })) {
    if (t.start < pos) continue;
    const close = lower.indexOf('</a>', t.end + 1);
    if (close === -1 || close - t.start > MAX_COMMENT_CHARS) break;
    out += html.slice(pos, t.start);
    const href = attrValue(t.attrs, 'href');
    out += href ? ` ${href} ` : ' ';
    pos = close + 4;
  }
  return out + html.slice(pos);
}

function scrub(text) {
  return String(text)
    .replace(EMAIL_RE, ' ')
    .replace(URL_RE, ' ')
    .replace(PHONE_RE, ' ')
    .replace(/\b(?:e-?mail|contact|apply|reach us)(?:\s+(?:at|to|us))?\s*:\s*(?=$|[|,;)\]])/gi, ' ')
    .replace(/\(\s*\)|\[\s*\]/g, ' ')
    .replace(/\s+/g, ' ')
    .replace(/^[\s,;:|–—-]+|[\s,;:|–—-]+$/g, '')
    .trim();
}

function splitHeader(line) {
  if (line.includes('|')) return line.split('|');
  const dash = line.split(/\s+[–—]\s+/);
  return dash.length >= 2 ? dash : [line];
}

/**
 * One top-level comment to a posting, or null when it is not a remote-friendly
 * (or UAE) role of interest. Pure: no network.
 * @param {any} comment Algolia item (`id`, `created_at`, `text`, `deleted`, `dead`)
 * @param {{ roleFocus?: boolean, entryName?: string }} [opts]
 */
export function parseHnPost(comment, opts = {}) {
  if (!comment || comment.deleted || comment.dead || typeof comment.text !== 'string' || !comment.text.trim()) return null;
  const id = String(comment.id ?? comment.objectID ?? '');
  const lines = toLines(comment.text);
  if (!lines.length || /^\[(?:dead|flagged)\]$/i.test(lines[0])) return null;
  const whole = lines.join('\n');
  const emailDomains = [...whole.matchAll(EMAIL_RE)].map((m) => m[1].toLowerCase());

  const header = lines[0];
  const rawFields = splitHeader(header).map((f) => f.trim());
  const fields = rawFields.map(scrub);
  const structured = rawFields.length >= 2;

  let company = '';
  let title = '';
  let locationText = '';
  if (structured) {
    company = fields[0].replace(/\([^)]*\)/g, ' ').replace(/\s+/g, ' ').trim();
    const rest = fields.slice(1).filter(Boolean);
    const loc = rest.filter((f) => describesWorkLocation(f));
    const other = rest.filter((f) => !TYPE_FIELD_RE.test(f) && !describesWorkLocation(f));
    locationText = loc.join(' | ');
    title = other.find((f) => ROLE_FIELD_RE.test(f) && f.length <= 300) ?? '';
    // A bare company line ("Acme | https://acme.example | Remote"): the header's only role words are in the prose.
    if (!company && rawFields[0]) company = domainLabel(whole.match(URL_RE)?.[0] ?? '');
  } else {
    locationText = fields[0];
    title = fields[0];
  }
  if (!title) title = 'Multiple roles';

  if (opts.roleFocus) {
    const window = `${header} ${lines.slice(1).join(' ')}`.slice(0, FOCUS_WINDOW + header.length);
    if (!FOCUS_RE.test(scrub(window))) return null;
  }

  const remote = classifyRemote(locationText).remote;
  if (!remote && !mentionsUae(locationText)) return null;

  const urls = [...whole.matchAll(URL_RE)].map((m) => usableUrl(m[0])).filter(Boolean);
  const jobUrl = urls.find(looksLikeJobUrl);
  const permalink = /^\d{1,12}$/.test(id) ? `https://news.ycombinator.com/item?id=${id}` : '';
  const url = jobUrl || permalink;
  if (!url) return null;
  if (!company) company = domainLabel(urls[0] ?? '') || sanitizeField(opts.entryName, COMPANY_MAX);

  const job = {
    title: sanitizeField(scrub(title), TITLE_MAX),
    url,
    company: sanitizeField(scrub(company), COMPANY_MAX),
    location: sanitizeField(scrub(locationText), LOCATION_MAX),
    locationPolicy: REMOTE_REGION_POLICY,
  };
  if (!job.title || !job.location) return null;
  // Scanner patch: carry the post text as the description (emails and phone numbers removed: they are
  // personal data of whoever posted, and the app never needs them).
  job.description = lines.join('\n').replace(EMAIL_RE, ' ').replace(PHONE_RE, ' ').replace(/[ \t]+/g, ' ').slice(0, 12000).trim();
  const posted = Date.parse(comment.created_at);
  if (Number.isFinite(posted) && posted > 0 && posted <= Date.now() + 86_400_000) job.postedAt = posted;
  if (!jobUrl) {
    const domain = emailDomains.find((d) => !FREE_MAIL.has(d));
    if (domain) job.note = `apply by email at ${domain}`;
  }
  return job;
}

/**
 * @param {{ robotsGate?: typeof robotsAllows, pacer?: typeof sharedHostPacer, now?: () => number }} [deps]
 * @returns {Provider}
 */
export function createHnProvider({ robotsGate = robotsAllows, pacer = sharedHostPacer, now = Date.now } = {}) {
  return {
    id: ID,

    detect(entry) {
      return entry?.provider === ID ? { url: SEARCH_URL } : null;
    },

    async fetch(entry, rawCtx) {
      const cfg = resolveHnConfig(entry);
      // Scanner patch: ctx.maxPages is the source's page cap (contract max_pages), not a health-probe flag.
      const probing = false;
      const pageCap = Number.isInteger(rawCtx?.maxPages) && rawCtx.maxPages > 0 ? rawCtx.maxPages : Infinity;
      const ctx = pacedCtx(rawCtx, cfg.intervalMs, pacer);
      const budget = createBudget(cfg.budgetMs, now);
      const get = async (url) => {
        await assertRobotsAllowed(url, robotsGate);
        return probing ? ctx.fetchJson(url, requestOpts()) : fetchJsonWithRetry(ctx, url, requestOpts(), RETRY_POLICY);
      };

      const threads = pickThreads(await get(SEARCH_URL), Math.min(pageCap, cfg.threads));
      if (!threads.length) throw new Error(`${ID}: could not find an "Ask HN: Who is hiring?" thread in the search results`);

      /** @type {any[]} */
      const jobs = [];
      const seenUrl = new Set();
      let stop = 'complete';
      let longThread = false;
      for (let n = 0; n < threads.length && stop === 'complete'; n++) {
        if (n > 0 && budget.exceeded()) { stop = 'budget'; break; }
        let item;
        try {
          item = await get(itemUrl(threads[n].id));
        } catch (err) {
          if (n === 0) throw err;
          console.error(`⚠️  ${ID}: thread ${threads[n].id} failed (${/** @type {Error} */ (err).message}); keeping ${jobs.length} postings`);
          stop = 'fetch-error';
          break;
        }
        if (Array.isArray(item?.children) && item.children.length > MAX_COMMENTS_PER_THREAD) longThread = true;
        const children = Array.isArray(item?.children) ? item.children.slice(0, MAX_COMMENTS_PER_THREAD) : [];
        for (const child of children) {
          const job = parseHnPost(child, { roleFocus: cfg.roleFocus, entryName: cfg.name });
          if (!job) continue;
          if (seenUrl.has(job.url)) {
            // Two comments pointing at one careers page: the second keeps its own permalink.
            const permalink = /^\d{1,12}$/.test(String(child.id)) ? `https://news.ycombinator.com/item?id=${child.id}` : '';
            if (!permalink || seenUrl.has(permalink)) continue;
            job.url = permalink;
          }
          seenUrl.add(job.url);
          jobs.push(job);
          if (jobs.length >= MAX_JOBS_PER_SOURCE) { stop = 'cap'; break; }
        }
      }
      if (stop === 'complete' && longThread) stop = 'cap';
      if (stop !== 'complete') markTruncated(jobs, stop, { fetched: jobs.length });
      return jobs;
    },
  };
}

/** @type {Provider} */
export default createHnProvider();
