// Turns what extractPage read into the ingest body of contract A6 (schema 1). Order of trust:
// 1. schema.org JobPosting JSON-LD, 2. the adapter's selectors, 3. Open Graph / document title ("text").
// Output is PLAIN TEXT only: tags are neutralised and control characters removed, because the server rejects HTML.

import { canonicalPageUrl, jobIdFromUrl } from "./adapters.js";
import { WALL_RULES } from "./walls.js";

export const TOOL_VERSION = "0.1.0";
const MAX = { title: 300, company: 200, location: 200, salary: 200, description: 60000 };
const TAG_LIKE = /<\s*(?:[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?|\/\s*[A-Za-z][A-Za-z0-9-]*\s*|!--[\s\S]*?--|![A-Za-z][^<>]*)>/g;
const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]/g;

const defang = (m) => "\u2039" + m.slice(1, -1) + "\u203a";

// Replacing a tag can reveal a new one ("<a <b>>" becomes "<a ‹b›>"), so repeat until nothing changes. Pathological
// nesting that still changes after a few passes gets every angle bracket replaced: the result can never be tag-like.
function neutraliseTags(text) {
  let current = text;
  for (let pass = 0; pass < 6; pass++) {
    const next = current.replace(TAG_LIKE, defang);
    if (next === current) return current;
    current = next;
  }
  return current.replace(TAG_LIKE, defang) === current ? current : current.replace(/</g, "\u2039").replace(/>/g, "\u203a");
}

// The server accepts only absolute https URLs in this shape and at most 2048 characters (contracts HttpsUrl).
const SERVER_HTTPS_URL = /^https:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::\d{1,5})?(?:[/?#]\S*)?$/;
export const acceptableUrl = (value) => typeof value === "string" && value.length >= 9 && value.length <= 2048 && SERVER_HTTPS_URL.test(value);

// A JSON-LD value may be a string, a {name} object or something else entirely: never "[object Object]".
export function asText(value) {
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  if (value && typeof value === "object" && typeof value.name === "string") return value.name;
  return "";
}

export function plain(value, max) {
  const text = neutraliseTags(String(value == null ? "" : value).replace(CONTROL, ""));
  return text.split("\n").map((line) => line.replace(/[ \t]+/g, " ").trim()).filter(Boolean).join("\n").slice(0, max).trim();
}

function oneLine(value, max) {
  return plain(value, max * 2).replace(/\s+/g, " ").slice(0, max).trim();
}

export function htmlToText(html, makeParser) {
  const parser = makeParser();
  const doc = parser.parseFromString("<!doctype html><html><body>" + String(html || "") + "</body></html>", "text/html");
  for (const node of doc.querySelectorAll("script, style, template, noscript")) node.remove();
  for (const node of doc.querySelectorAll("br, p, div, li, h1, h2, h3, h4, h5, h6, tr")) node.append("\n");
  return doc.body ? doc.body.textContent || "" : "";
}

function asArray(value) {
  return Array.isArray(value) ? value : value == null ? [] : [value];
}

function findJobPosting(blocks) {
  const stack = [];
  for (const block of blocks) {
    try {
      stack.push(JSON.parse(block));
    } catch (error) {
      // ignore malformed JSON-LD
    }
  }
  while (stack.length) {
    const node = stack.pop();
    if (Array.isArray(node)) {
      stack.push(...node);
    } else if (node && typeof node === "object") {
      if (asArray(node["@type"]).includes("JobPosting")) return node;
      if (node["@graph"]) stack.push(...asArray(node["@graph"]));
    }
  }
  return null;
}

function locationText(job) {
  for (const place of asArray(job.jobLocation)) {
    const address = place && place.address;
    if (typeof address === "string") return address;
    if (address && typeof address === "object") {
      const parts = [address.addressLocality, address.addressRegion, address.addressCountry]
        .map((part) => (part && typeof part === "object" ? part.name : part)).filter(Boolean);
      if (parts.length) return parts.join(", ");
    }
  }
  return "";
}

function salaryText(job) {
  const salary = job.baseSalary;
  if (!salary || typeof salary !== "object") return "";
  const value = salary.value;
  const unit = value && value.unitText ? ` per ${String(value.unitText).toLowerCase()}` : "";
  if (value && typeof value === "object" && (value.minValue || value.maxValue)) {
    return `${salary.currency || ""} ${value.minValue ?? ""}-${value.maxValue ?? ""}${unit}`.trim();
  }
  return value && typeof value !== "object" ? `${salary.currency || ""} ${value}${unit}`.trim() : "";
}

function employmentType(job) {
  const kinds = asArray(job.employmentType).map((k) => String(k).toUpperCase());
  if (kinds.includes("FULL_TIME")) return "full_time";
  if (kinds.some((k) => k === "CONTRACTOR" || k === "CONTRACT" || k === "TEMPORARY")) return "contract";
  return null;
}

function workplace(job, locationValue) {
  if (String(job.jobLocationType || "").toUpperCase() === "TELECOMMUTE") return "remote";
  return /^remote\b/i.test(locationValue) ? "remote" : null;
}

function isoDate(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ""));
  return match ? match[0] : null;
}

function splitTitle(raw) {
  const parts = String(raw || "").split(/\s+(?:-|\||\u2013|\u2014|at)\s+/);
  return parts.length >= 2 ? { title: parts[0], company: parts[1] } : { title: raw || "", company: "" };
}

/**
 * @returns {{ok: true, body: object} | {ok: false, reason: string, missing: string[]}}
 */
export function buildPosting(raw, adapter, options) {
  const pageUrl = canonicalPageUrl(adapter, raw.url);
  if (!pageUrl || !acceptableUrl(pageUrl)) return { ok: false, reason: "only https pages with a normal address can be saved", missing: ["page_url"] };
  const job = findJobPosting(raw.jsonld || []);
  const missing = [];
  let method = "text";
  let title = "";
  let company = "";
  let locationValue = "";
  let description = "";
  let salary = "";
  let posted = null;
  let employment = null;
  let place = null;
  let applyUrl = null;

  if (job) {
    method = "jsonld";
    title = asText(job.title);
    company = asText(job.hiringOrganization);
    locationValue = locationText(job);
    description = htmlToText(job.description, options.makeParser);
    salary = salaryText(job);
    posted = isoDate(job.datePosted);
    employment = employmentType(job);
    place = workplace(job, locationValue);
    applyUrl = acceptableUrl(job.url) && job.url !== raw.url ? job.url : null;
  }
  const f = raw.fields || {};
  const usedSelectors = (!title && f.title) || (!company && f.company) || (!description && f.description);
  if (usedSelectors) {
    title = title || f.title || "";
    company = company || f.company || "";
    description = description || f.description || "";
    if (method !== "jsonld") method = "selectors";
  }
  locationValue = locationValue || f.location || "";
  salary = salary || f.salary || "";
  place = place || workplace(job || {}, locationValue);
  if (!title) {
    const og = raw.og || {};
    const guess = splitTitle(og["og:title"] || raw.title);
    title = guess.title;
    company = company || guess.company || og["og:site_name"] || "";
    description = description || og["og:description"] || og.description || "";
  }
  if (!title) missing.push("title");
  if (!company) missing.push("company");
  const cleanDescription = plain(description, MAX.description);
  if (cleanDescription.length < WALL_RULES.minDescriptionChars) missing.push("description");
  if (!title || !cleanDescription || cleanDescription.length < WALL_RULES.minDescriptionChars) {
    return { ok: false, reason: "could not read this job page (title or description missing)", missing };
  }
  const reported = [];
  if (!company) reported.push("company");
  if (!locationValue) reported.push("location");
  if (!posted) reported.push("posted_at");
  if (!salary) reported.push("salary_text");
  const confidence = method === "jsonld" && company ? "high" : company && method !== "text" ? "medium" : "low";

  const sourceJobId = jobIdFromUrl(adapter, raw.url);
  const body = {
    id: options.newId(),
    schema: 1,
    capture: {
      method: "extension_click",
      tool_version: TOOL_VERSION,
      captured_at: options.now(),
      page_url: pageUrl,
      page_title: raw.title ? oneLine(raw.title, 300) : null,
    },
    source: adapter.source,
    source_job_id: sourceJobId,
    title: oneLine(title, MAX.title),
    company: oneLine(company || "Unknown company", MAX.company),
    company_url: null,
    location: locationValue ? oneLine(locationValue, MAX.location) : null,
    workplace: place,
    employment_type: employment,
    posted_at: posted,
    apply_url: applyUrl,
    salary_text: salary ? oneLine(salary, MAX.salary) : null,
    description_text: cleanDescription,
    extraction: { method, confidence, missing: reported },
  };
  return { ok: true, body };
}
