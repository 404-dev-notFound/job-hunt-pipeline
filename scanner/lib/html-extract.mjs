// Small, dependency-free helpers for reading a fetched posting page. All input is untrusted text:
// every step is a bounded linear scan; nothing is executed and no markup is trusted.

import { htmlToText } from "../vendor/providers/_html-to-text.mjs";
import { decodeEntities } from "../vendor/providers/_html-entities.mjs";
import { descriptionRegion, MIN_DESCRIPTION_CHARS } from "./posting-detail.mjs";
import { clip, stripTags, defuseOpeners, elementInner, metaContent, asciiLower, removeActiveContent } from "./safe-html.mjs";

export { stripTags };

const MAX_LD_BLOCKS = 20;
const MAX_CONTROL_SCAN = 5000;
const MAX_LD_BYTES = 512 * 1024;
/** Largest page prefix any scan below looks at (the transport already caps bodies at 2 MiB). */
const MAX_PAGE_SCAN = 2 * 1024 * 1024;
/** Parsed JSON-LD nodes (flattening @graph and arrays). */
export function extractJsonLd(html) {
  const nodes = [];
  const s = clip(html, MAX_PAGE_SCAN);
  const lower = asciiLower(s);
  let blocks = 0;
  let from = 0;
  for (;;) {
    const open = lower.indexOf("<script", from);
    if (open === -1) break;
    const gt = s.indexOf(">", open);
    if (gt === -1) break;
    const close = lower.indexOf("</script", gt + 1);
    if (close === -1) break;
    from = close + 1;
    if (!/\btype\s*=\s*["']?application\/ld\+json/i.test(s.slice(open, Math.min(gt + 1, open + 2048)))) continue;
    if (++blocks > MAX_LD_BLOCKS) break;
    if (close - gt > MAX_LD_BYTES) continue;
    let parsed;
    try { parsed = JSON.parse(s.slice(gt + 1, close).trim()); } catch { continue; }
    const stack = [parsed];
    while (stack.length && nodes.length < 200) {
      const n = stack.pop();
      if (Array.isArray(n)) stack.push(...n);
      else if (n && typeof n === "object") {
        nodes.push(n);
        if (Array.isArray(n["@graph"])) stack.push(...n["@graph"]);
      }
    }
  }
  return nodes;
}

const isType = (node, type) => [].concat(node["@type"] ?? []).some((t) => String(t).toLowerCase() === type.toLowerCase());
export const findJobPosting = (nodes) => nodes.find((n) => isType(n, "JobPosting")) ?? null;

const textOf = (v) => (typeof v === "string" ? v : typeof v === "number" ? String(v) : "");

function placeText(place) {
  const a = place?.address;
  if (typeof a === "string") return a;
  if (!a || typeof a !== "object") return "";
  const country = typeof a.addressCountry === "object" ? textOf(a.addressCountry?.name) : textOf(a.addressCountry);
  return [textOf(a.addressLocality), textOf(a.addressRegion), country].filter(Boolean).join(", ");
}

/** JSON-LD JobPosting -> provider-style raw job (consumed by toScannerJob). */
export function jobFromJsonLd(posting, pageUrl) {
  const places = [].concat(posting.jobLocation ?? []).map(placeText).filter(Boolean);
  const remote = String(posting.jobLocationType ?? "").toUpperCase() === "TELECOMMUTE";
  const org = posting.hiringOrganization;
  const identifier = posting.identifier && typeof posting.identifier === "object" ? textOf(posting.identifier.value) : textOf(posting.identifier);
  const date = (v) => { const ms = Date.parse(textOf(v)); return Number.isNaN(ms) ? undefined : ms; };
  let salary;
  const base = posting.baseSalary;
  if (base && typeof base === "object") {
    const v = base.value && typeof base.value === "object" ? base.value : base;
    const min = Number(v.minValue ?? v.value);
    const max = Number(v.maxValue ?? v.value);
    const unit = textOf(v.unitText).toLowerCase();
    const period = { hour: "hour", day: "day", week: "week", month: "month", year: "year", annual: "year" }[unit] ?? undefined;
    if (Number.isFinite(min) || Number.isFinite(max)) {
      salary = { currency: textOf(base.currency), period, ...(period ? { posted: { min: Number.isFinite(min) ? min : undefined, max: Number.isFinite(max) ? max : undefined } } : { min: Number.isFinite(min) ? min : undefined, max: Number.isFinite(max) ? max : undefined }) };
    }
  }
  const html = textOf(posting.description);
  return {
    title: textOf(posting.title),
    url: pageUrl,
    company: typeof org === "string" ? org : textOf(org?.name),
    location: [...places, ...(remote ? ["Remote"] : [])].join(" / "),
    locations: places,
    workplaceType: remote ? "remote" : undefined,
    postedAt: date(posting.datePosted),
    closesAt: date(posting.validThrough),
    requisitionId: identifier || undefined,
    description: htmlToText(decodeIfEncoded(html), { cap: 12000 }),
    descriptionHtml: decodeIfEncoded(html),
    salary,
  };
}

// JSON-LD descriptions are sometimes entity-encoded HTML ("&lt;p&gt;"); decode once when there are no tags.
function decodeIfEncoded(html) {
  return /<[a-z/]/i.test(html) || !/&lt;/i.test(html) ? html : decodeEntities(html);
}

/**
 * A page with its active content (scripts, styles, frames, templates) and comments removed over the WHOLE page
 * budget in one linear pass. Everything that reads visible text or links starts here: clipping first would let
 * 300 KB of inline CSS push the closure banner or the job text out of view.
 */
let lastCleanInput = null;
let lastCleanOutput = "";
export const cleanPageHtml = (html) => {
  // One page is read by several functions in a row (text, apply controls, job): clean it once.
  if (typeof html === "string" && html === lastCleanInput) return lastCleanOutput;
  const out = removeActiveContent(html, MAX_PAGE_SCAN, { dropComments: true });
  lastCleanInput = typeof html === "string" ? html : null;
  lastCleanOutput = out;
  return out;
};

/** Fallback when a page has no JobPosting JSON-LD: title and visible text only. */
export function jobFromPage(html, pageUrl) {
  const page = cleanPageHtml(html);
  const title = decodeEntities(metaContent(page, "og:title")).trim()
    || decodeEntities(stripTags(elementInner(page, "title", MAX_PAGE_SCAN))).replace(/\s+/g, " ").trim()
    || decodeEntities(stripTags(elementInner(page, "h1", MAX_PAGE_SCAN))).replace(/\s+/g, " ").trim();
  const company = decodeEntities(metaContent(page, "og:site_name")).trim() || new URL(pageUrl).hostname.replace(/^www\./, "");
  const body = elementInner(page, "main", MAX_PAGE_SCAN) || elementInner(page, "body", MAX_PAGE_SCAN) || page;
  return { title, url: pageUrl, company, description: htmlToText(body, { cap: 12000, budget: MAX_PAGE_SCAN }), descriptionHtml: body, location: "" };
}

/** The posting of a fetched page and where its text was found
 * (`jsonld`, `region`: the element marked as the description, `page`: everything visible, menus included). */
export function jobFromHtml(html, pageUrl) {
  const posting = findJobPosting(extractJsonLd(html));
  const ld = posting ? jobFromJsonLd(posting, pageUrl) : null;
  if (ld && ld.title.trim() && ld.company.trim() && ld.description.length >= MIN_DESCRIPTION_CHARS) return { raw: ld, jsonld: true, from: "jsonld" };
  const page = jobFromPage(html, pageUrl);
  // Structured data can be incomplete (no title, no employer, a one-line teaser): the page fills only what is missing.
  const known = ld ? { ...ld, title: ld.title.trim() ? ld.title : page.title, company: ld.company.trim() ? ld.company : page.company } : page;
  if (known.description.length >= MIN_DESCRIPTION_CHARS && ld) return { raw: known, jsonld: true, from: "jsonld" };
  const region = descriptionRegion(cleanPageHtml(html));
  const text = region ? htmlToText(region, { cap: 12000, budget: MAX_PAGE_SCAN }) : "";
  if (text.length >= MIN_DESCRIPTION_CHARS) return { raw: { ...known, description: text, descriptionHtml: region }, jsonld: Boolean(ld), from: "region" };
  if (ld && ld.description) return { raw: known, jsonld: true, from: "jsonld" };
  return { raw: { ...known, description: page.description, descriptionHtml: page.descriptionHtml }, jsonld: Boolean(ld), from: "page" };
}

/** Link and button texts, the "apply control" evidence the liveness classifier reads. One linear pass. */
export function applyControls(html, max = 100) {
  const s = cleanPageHtml(html);
  const lower = asciiLower(s);
  const out = [];
  let from = 0;
  let nextA = lower.indexOf("<a", 0);
  let nextButton = lower.indexOf("<button", 0);
  for (let attempts = 0; out.length < max && attempts < MAX_CONTROL_SCAN; attempts++) {
    // Each of the two searches only moves forward and a miss (-1) is final, so the whole walk is linear.
    if (nextA !== -1 && nextA < from) nextA = lower.indexOf("<a", from);
    if (nextButton !== -1 && nextButton < from) nextButton = lower.indexOf("<button", from);
    const open = nextA === -1 ? nextButton : nextButton === -1 ? nextA : Math.min(nextA, nextButton);
    if (open === -1) break;
    const name = open === nextButton ? "button" : "a";
    from = open + 1;
    const after = lower.charCodeAt(open + 1 + name.length);
    if (!(after === 62 || after === 32 || after === 10 || after === 9 || after === 13 || after === 47)) continue;
    const gt = s.indexOf(">", open);
    if (gt === -1) break;
    // Apply controls are short: only a bounded window after the opener is read.
    const window = s.slice(gt + 1, gt + 400);
    const close = asciiLower(window).indexOf(`</${name}`);
    if (close === -1) continue;
    const t = decodeEntities(stripTags(window.slice(0, close))).replace(/\s+/g, " ").trim();
    if (t && t.length <= 80) out.push(t);
    from = gt + 1;
  }
  return out;
}

/** Visible text of a page: active content removed over the full page first, then the text is clipped. */
export const pageText = (html, cap = 20000) => htmlToText(cleanPageHtml(html), { cap, budget: MAX_PAGE_SCAN });
