// Small, dependency-free helpers for reading a fetched posting page. All input is untrusted text:
// every step is a bounded linear scan; nothing is executed and no markup is trusted.

import { htmlToText } from "../vendor/providers/_html-to-text.mjs";
import { decodeEntities } from "../vendor/providers/_html-entities.mjs";

/** Remove tag-like sequences until none are left (a single pass can re-form a tag from what remains). */
export function stripTags(text) {
  let s = String(text);
  for (let i = 0; i < 10; i++) {
    const next = s.replace(/<[^>]*>/g, " ");
    if (next === s) break;
    s = next;
  }
  return s.replace(/[<>]/g, " ");
}

const MAX_LD_BLOCKS = 20;
const MAX_LD_BYTES = 512 * 1024;
const LD_BLOCK = /<script\b[^>]*\btype\s*=\s*["']?application\/ld\+json["']?[^>]*>([\s\S]*?)<\/script\s*>/gi;

/** Parsed JSON-LD nodes (flattening @graph and arrays). */
export function extractJsonLd(html) {
  const nodes = [];
  let blocks = 0;
  for (const m of String(html).matchAll(LD_BLOCK)) {
    if (++blocks > MAX_LD_BLOCKS) break;
    if (m[1].length > MAX_LD_BYTES) continue;
    let parsed;
    try { parsed = JSON.parse(m[1].trim()); } catch { continue; }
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

const meta = (html, key) => {
  const re = new RegExp(`<meta\\b[^>]*\\b(?:property|name)\\s*=\\s*["']${key}["'][^>]*>`, "i");
  const tag = re.exec(html)?.[0];
  const content = tag && /\bcontent\s*=\s*"([^"]*)"|\bcontent\s*=\s*'([^']*)'/i.exec(tag);
  return content ? decodeEntities(content[1] ?? content[2] ?? "") : "";
};

/** Fallback when a page has no JobPosting JSON-LD: title and visible text only. */
export function jobFromPage(html, pageUrl) {
  const title = meta(html, "og:title") || decodeEntities(/<title[^>]*>([\s\S]*?)<\/title>/i.exec(html)?.[1] ?? "").trim() || stripTags(decodeEntities(/<h1[^>]*>([\s\S]*?)<\/h1>/i.exec(html)?.[1] ?? "")).trim();
  const company = meta(html, "og:site_name") || new URL(pageUrl).hostname.replace(/^www\./, "");
  const body = /<main\b[\s\S]*?<\/main>/i.exec(html)?.[0] ?? /<body\b[\s\S]*<\/body>/i.exec(html)?.[0] ?? html;
  return { title, url: pageUrl, company, description: htmlToText(body, { cap: 12000 }), location: "" };
}

/** Link and button texts, the "apply control" evidence the liveness classifier reads. */
export function applyControls(html, max = 100) {
  const out = [];
  for (const m of String(html).matchAll(/<(a|button)\b[^>]*>([\s\S]*?)<\/\1\s*>/gi)) {
    const t = stripTags(decodeEntities(stripTags(m[2]))).replace(/\s+/g, " ").trim();
    if (t && t.length <= 80) out.push(t);
    if (out.length >= max) break;
  }
  return out;
}

export const pageText = (html, cap = 20000) => htmlToText(html, { cap });
