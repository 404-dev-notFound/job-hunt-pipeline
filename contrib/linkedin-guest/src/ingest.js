// Posts to YOUR local app only. Auth is the contrib-scoped ingest token from the environment (never argv, never
// stored). No Origin header is sent (the app requires contrib tokens to have none); no cookies.
import { randomUUID } from "node:crypto";

export const TOOL_VERSION = "0.1.0";
export const DEFAULT_APP = "http://127.0.0.1:8765";
const TAG_LIKE = /<\s*(?:[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?|\/\s*[A-Za-z][A-Za-z0-9-]*\s*|!--[\s\S]*?--|![A-Za-z][^<>]*)>/g;
const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]/g;

export function appBase(value = DEFAULT_APP) {
  const parsed = new URL(value);
  if (parsed.protocol !== "http:" || !["127.0.0.1", "localhost"].includes(parsed.hostname) || parsed.username || parsed.password) {
    throw new Error("the app address must be http://127.0.0.1:<port> (this tool only talks to your own machine)");
  }
  return parsed.origin;
}

const plain = (value, max) =>
  String(value ?? "").replace(CONTROL, "").replace(TAG_LIKE, (m) => "\u2039" + m.slice(1, -1) + "\u203a").split("\n")
    .map((line) => line.replace(/[ \t]+/g, " ").trim()).filter(Boolean).join("\n").slice(0, max).trim();
const oneLine = (value, max) => plain(value, max * 2).replace(/\s+/g, " ").slice(0, max).trim();

export function buildBody(job, { now = () => new Date().toISOString(), newId = randomUUID } = {}) {
  const employment = /full[- ]time/i.test(job.employmentType || "") ? "full_time" : /contract/i.test(job.employmentType || "") ? "contract" : null;
  const location = job.location ? oneLine(job.location, 200) : null;
  const missing = ["posted_at", "salary_text"];
  if (!location) missing.push("location");
  return {
    id: newId(),
    schema: 1,
    capture: { method: "guest_cli", tool_version: TOOL_VERSION, captured_at: now(), page_url: `https://www.linkedin.com/jobs/view/${job.id}/`, page_title: null },
    source: "linkedin",
    source_job_id: String(job.id),
    title: oneLine(job.title || "Untitled", 300) || "Untitled",
    company: oneLine(job.company || "Unknown company", 200) || "Unknown company",
    company_url: null,
    location,
    workplace: /^remote\b/i.test(job.location || "") ? "remote" : null,
    employment_type: employment,
    posted_at: null,
    apply_url: null,
    salary_text: null,
    description_text: plain(job.description || "", 60000),
    extraction: { method: "selectors", confidence: "medium", missing },
  };
}

async function post(fetchFn, base, token, path, body) {
  const response = await fetchFn(`${base}${path}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify(body),
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(15000),
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  return { status: response.status, data };
}

/**
 * One cheap check before the first LinkedIn request: an empty object sent to the postings endpoint. The app checks
 * the token and its binding BEFORE it reads the body, so 401/403/429 are real answers and 422 means "the token works"
 * (nothing is stored). Whether the T3 tier is switched on is only known after a valid body (the app checks it
 * then); a first-post 403 therefore still ends the run, after at most the search and one page request.
 */
export async function checkApp(fetchFn, base, token) {
  let result;
  try {
    result = await post(fetchFn, base, token, "/api/ingest/v1/postings", {});
  } catch {
    return { ok: false, message: `Your app is not reachable at ${base}. Start it first; nothing was requested from LinkedIn.` };
  }
  if (result.status === 422) return { ok: true };
  const reasons = { 401: "the app did not accept the token", 403: "the app refused this token (it must be a contrib token with the T3 tier switched on)", 429: "the app asks you to slow down" };
  return { ok: false, message: `${reasons[result.status] ?? `the app answered ${result.status}`}; nothing was requested from LinkedIn.` };
}

export const postPosting = (fetchFn, base, token, body) => post(fetchFn, base, token, "/api/ingest/v1/postings", body);

export function postWall(fetchFn, base, token, wall, evidence, now = () => new Date().toISOString()) {
  return post(fetchFn, base, token, "/api/ingest/v1/events", {
    type: "wall", source: "linkedin", wall, url: "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search", at: now(),
    evidence: oneLine(evidence, 300),
  });
}
