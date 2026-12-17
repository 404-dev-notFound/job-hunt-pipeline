// Provider job -> contract `ScannerJob` (models.py ScannerJob / scanner.schema.json).
//
// Providers return the upstream normalised Job shape (title, url, company, location, locations,
// country, workplaceType, description, postedAt as epoch ms, salary, listingIdentity,
// requisitionId, language, trustScore ...). Everything below is treated as DATA: tags are
// neutralised, control characters dropped, every field capped, and anything that cannot satisfy
// the contract is dropped or nulled rather than sent.

import { dropLoneSurrogates, truncateUnits } from "./ndjson.mjs";
import { remoteScopeOf } from "./remote-scope.mjs";
import { buildTrustValidator } from "../vendor/providers/_trust-validator.mjs";
import { REMOTE_REGION_POLICY } from "../vendor/lib/remote-region.mjs";
import { countryNameFromIso } from "../vendor/providers/_country.mjs";

export const CAPS = Object.freeze({
  title: 300, url: 2048, company: 200, location: 200, locations: 20, locationItem: 200, requisitionId: 100, language: 8,
  descriptionText: 12000, descriptionHtmlRaw: 120000, salaryText: 200, trustFlags: 20, trustFlag: 40, identity: 200, identityProvider: 40,
});

// Same tag grammar the contract's PlainText validator rejects (models.py _HTML_TAG).
const TAG_LIKE = /<\s*(?:[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?|\/\s*[A-Za-z][A-Za-z0-9-]*\s*|!--.*?--|![A-Za-z][^<>]*)>/gs;
const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
const HTTPS_URL = /^https:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::\d{1,5})?(?:[/?#]\S*)?$/;
const ISO_COUNTRY = /^[A-Z]{2}$/;
const CURRENCY = /^[A-Z]{3}$/;
const PERIODS = new Set(["hour", "day", "week", "month", "year"]);
const WORKPLACE = new Set(["remote", "hybrid", "onsite"]);
const PROVIDER_ID = /^[a-z][a-z0-9_-]*$/;
const trustOf = buildTrustValidator({});

/** Plain, bounded text: no tag-like sequences, no control characters, no lone surrogates. */
export function cleanText(value, max, { multiline = false } = {}) {
  if (typeof value !== "string") return "";
  let s = dropLoneSurrogates(value).replace(CONTROL, " ").replace(TAG_LIKE, " ");
  s = multiline ? s.replace(/[ \t]+/g, " ").replace(/\n{3,}/g, "\n\n") : s.replace(/\s+/g, " ");
  return truncateUnits(s.trim(), max);
}

/** An https URL the contract accepts, or null. The URL is re-serialised by the URL parser. */
export function httpsUrl(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  let href;
  try {
    const u = new URL(value.trim());
    if (u.protocol !== "https:" || u.username || u.password) return null;
    u.hash = u.hash.length > 1 ? u.hash : "";
    href = u.href;
  } catch {
    return null;
  }
  return href.length >= 9 && href.length <= CAPS.url && HTTPS_URL.test(href) ? href : null;
}

function isoDate(ms, { future = 3 * 86_400_000 } = {}) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return null;
  const d = new Date(ms);
  const year = d.getUTCFullYear();
  if (Number.isNaN(d.getTime()) || year < 2000 || d.getTime() > Date.now() + future) return null;
  return d.toISOString();
}

function countryOf(value) {
  if (typeof value !== "string") return null;
  const code = value.trim().toUpperCase();
  return ISO_COUNTRY.test(code) && countryNameFromIso(code) ? code : null;
}

function salaryOf(raw) {
  if (!raw || typeof raw !== "object") return null;
  const posted = raw.posted && typeof raw.posted === "object" ? raw.posted : null;
  const period = typeof raw.period === "string" && PERIODS.has(raw.period) ? raw.period : null;
  const useMin = posted && period ? posted.min : raw.min;
  const useMax = posted && period ? posted.max : raw.max;
  const num = (n) => (typeof n === "number" && Number.isFinite(n) && n >= 0 ? n : null);
  const min = num(useMin);
  const max = num(useMax);
  if (min === null && max === null) return null;
  const currency = typeof raw.currency === "string" && CURRENCY.test(raw.currency.trim().toUpperCase()) ? raw.currency.trim().toUpperCase() : null;
  // Without a posted period the bounds are the provider's annualised figures.
  const outPeriod = posted && period ? period : "year";
  return { min, max, currency, period: outPeriod, text: null };
}

function identityOf(raw) {
  if (!raw || typeof raw !== "object") return null;
  const { ats_provider: provider, board_slug: board, posting_id: id } = raw;
  const ok = (v, max) => typeof v === "string" && v.length >= 1 && v.length <= max && !/[\u0000-\u001f\u007f]/.test(v);
  if (!ok(provider, CAPS.identityProvider) || !PROVIDER_ID.test(provider) || !ok(board, CAPS.identity) || !ok(id, CAPS.identity)) return null;
  return { ats_provider: provider, board_slug: board, posting_id: id };
}

/** Light removal of active content from raw HTML; the downstream guard treats the rest as hostile data. */
export function stripActiveHtml(html, max = CAPS.descriptionHtmlRaw) {
  if (typeof html !== "string" || !html) return null;
  let s = dropLoneSurrogates(html).replace(CONTROL, " ");
  for (let i = 0; i < 3; i++) {
    s = s
      .replace(/<(script|style|iframe|object|embed|noscript|template)\b[\s\S]*?<\/\1\s*>/gi, " ")
      .replace(/<(?:script|style|iframe|object|embed|noscript|template)\b[^>]*>/gi, " ");
  }
  s = s.replace(/\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, "");
  s = truncateUnits(s.trim(), max);
  return s || null;
}

/**
 * @param {Record<string, any>} raw provider job
 * @param {{ name?: string }} entry source entry (company fallback)
 * @returns {{ job: Record<string, any> } | { dropped: string }}
 */
export function toScannerJob(raw, entry = {}) {
  if (!raw || typeof raw !== "object") return { dropped: "not_object" };
  const title = cleanText(raw.title, CAPS.title);
  if (!title) return { dropped: "no_title" };
  const url = httpsUrl(raw.url);
  if (!url) return { dropped: "bad_url" };
  const company = cleanText(raw.company, CAPS.company) || cleanText(entry?.name, CAPS.company);
  if (!company) return { dropped: "no_company" };

  const location = cleanText(raw.location, CAPS.location) || null;
  const locations = (Array.isArray(raw.locations) ? raw.locations : []).slice(0, CAPS.locations)
    .map((l) => cleanText(l, CAPS.locationItem)).filter(Boolean);
  const policy = raw.locationPolicy === REMOTE_REGION_POLICY;
  const scope = policy ? remoteScopeOf(raw.location) : { scope: null, remote: false, unresolved: false };

  const trust = trustOf({ url, company });
  const flags = [...trust.flags];
  const sourceScore = typeof raw.trustScore === "number" ? Math.min(100, Math.max(0, raw.trustScore)) : trust.score;
  for (const f of Array.isArray(raw.trustFlags) ? raw.trustFlags : []) if (typeof f === "string") flags.push(f);
  if (scope.unresolved) flags.push("scope_unknown");
  if (policy) flags.push("community_source");

  const workplace = WORKPLACE.has(raw.workplaceType) ? raw.workplaceType : (policy && scope.remote ? "remote" : null);
  const job = {
    title,
    url,
    applyUrl: httpsUrl(raw.applyUrl),
    company,
    location,
    locations,
    country: countryOf(raw.country),
    workplaceType: workplace,
    postedAt: isoDate(raw.postedAt),
    closesAt: isoDate(raw.closesAt, { future: 3 * 365 * 86_400_000 }),
    requisitionId: cleanText(raw.requisitionId, CAPS.requisitionId) || null,
    language: typeof raw.language === "string" && /^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,4})?$/.test(raw.language.trim()) && raw.language.trim().length <= CAPS.language ? raw.language.trim() : null,
    listingIdentity: identityOf(raw.listingIdentity),
    salary: salaryOf(raw.salary),
    descriptionText: cleanText(raw.description, CAPS.descriptionText, { multiline: true }),
    descriptionHtmlRaw: stripActiveHtml(raw.descriptionHtml),
    trust: {
      score: Math.round(sourceScore) / 100,
      flags: [...new Set(flags)].slice(0, CAPS.trustFlags).map((f) => truncateUnits(String(f), CAPS.trustFlag)),
    },
  };
  if (policy) job.remoteScope = scope.scope;
  return { job };
}
