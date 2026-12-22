import { test } from "node:test";
import assert from "node:assert/strict";
import { parseHTML } from "linkedom";
import { captureCurrentPage } from "../src/capture.js";
import { pickAdapter, canonicalPageUrl, jobIdFromUrl } from "../src/adapters.js";
import { detectWall } from "../src/walls.js";
import { depsFor, fixture } from "./helpers.mjs";

const LINKEDIN = "https://www.linkedin.com/jobs/view/4100000001/?trackingId=abc&refId=def";

function sent(calls) {
  assert.equal(calls.length, 1, "exactly one request to the app");
  return JSON.parse(calls[0].init.body);
}

test("JSON-LD JobPosting is read first and sent as plain text with high confidence", async () => {
  const { deps, calls } = depsFor("linkedin_jsonld.html", LINKEDIN);
  const result = await captureCurrentPage(deps);
  assert.equal(result.status, "saved");
  const body = sent(calls);
  assert.equal(calls[0].target, "http://127.0.0.1:8765/api/ingest/v1/postings");
  assert.equal(calls[0].init.headers.Authorization, "Bearer jhp_it_" + "A".repeat(43));
  assert.equal(calls[0].init.credentials, "omit");
  assert.equal(body.schema, 1);
  assert.deepEqual(body.capture, {
    method: "extension_click", tool_version: "0.1.0", captured_at: "2026-12-09T10:21:00.000Z",
    page_url: "https://www.linkedin.com/jobs/view/4100000001/", page_title: "Machine Learning Engineer - Acme Example Ltd | LinkedIn",
  });
  assert.equal(body.source, "linkedin");
  assert.equal(body.source_job_id, "4100000001");
  assert.equal(body.title, "Machine Learning Engineer");
  assert.equal(body.company, "Acme Example Ltd");
  assert.equal(body.location, "Example City, Exampleland");
  assert.equal(body.employment_type, "full_time");
  assert.equal(body.posted_at, "2026-12-07");
  assert.match(body.salary_text, /AED 25000-32000 per month/);
  assert.deepEqual(body.extraction, { method: "jsonld", confidence: "high", missing: [] });
  assert.ok(!/<[a-z/]/i.test(body.description_text), "no HTML tags in the description");
  assert.ok(!body.description_text.includes("stealCookies"), "script content never survives");
  assert.match(body.description_text, /Python\nSQL/);
});

test("LinkedIn selectors are the fallback when the page has no JSON-LD", async () => {
  const { deps, calls } = depsFor("linkedin_selectors.html", "https://www.linkedin.com/jobs/view/data-scientist-at-globex-4100000002");
  assert.equal((await captureCurrentPage(deps)).status, "saved");
  const body = sent(calls);
  assert.equal(body.title, "Data Scientist");
  assert.equal(body.company, "Globex Sample GmbH");
  assert.equal(body.location, "Remote, Exampleland");
  assert.equal(body.workplace, "remote");
  assert.equal(body.source_job_id, "4100000002");
  assert.equal(body.extraction.method, "selectors");
  assert.equal(body.extraction.confidence, "medium");
  assert.ok(body.extraction.missing.includes("posted_at"));
});

test("Indeed adapter keeps only the job key in the page URL", async () => {
  const { deps, calls } = depsFor("indeed_selectors.html", "https://ae.indeed.com/viewjob?jk=0123456789abcdef&from=serp&tk=secret#frag");
  assert.equal((await captureCurrentPage(deps)).status, "saved");
  const body = sent(calls);
  assert.equal(body.capture.page_url, "https://ae.indeed.com/viewjob?jk=0123456789abcdef");
  assert.equal(body.source, "indeed");
  assert.equal(body.source_job_id, "0123456789abcdef");
  assert.equal(body.company, "Initech Sample LLC");
});

test("Wellfound JSON-LD inside @graph with array types and a string organisation", async () => {
  const { deps, calls } = depsFor("wellfound_jsonld.html", "https://wellfound.com/jobs/3300001-founding-ml-engineer?utm_source=x");
  assert.equal((await captureCurrentPage(deps)).status, "saved");
  const body = sent(calls);
  assert.equal(body.source, "wellfound");
  assert.equal(body.company, "Hooli Example");
  assert.equal(body.workplace, "remote");
  assert.equal(body.employment_type, "contract");
  assert.equal(body.capture.page_url, "https://wellfound.com/jobs/3300001-founding-ml-engineer");
});

test("hiring.cafe page without selectors falls back to Open Graph (text, low confidence)", async () => {
  const { deps, calls } = depsFor("hiringcafe_og.html", "https://hiring.cafe/viewjob/aB3dE5fG7hJ9");
  assert.equal((await captureCurrentPage(deps)).status, "saved");
  const body = sent(calls);
  assert.equal(body.source, "hiringcafe");
  assert.equal(body.title, "Research Engineer");
  assert.equal(body.company, "Stark Example Co");
  assert.equal(body.extraction.method, "text");
  assert.equal(body.extraction.confidence, "low");
});

test("an unknown site is read generically and labelled other", async () => {
  const { deps, calls } = depsFor("hiringcafe_og.html", "https://jobs.example.com/acme/openings/1042?utm=1");
  assert.equal((await captureCurrentPage(deps)).status, "saved");
  const body = sent(calls);
  assert.equal(body.source, "other");
  assert.equal(body.source_job_id, null);
  assert.equal(body.capture.page_url, "https://jobs.example.com/acme/openings/1042");
});

test("http pages are never captured", async () => {
  const { deps, calls } = depsFor("hiringcafe_og.html", "http://jobs.example.com/a");
  const result = await captureCurrentPage(deps);
  assert.notEqual(result.status, "saved");
  assert.ok(calls.every((c) => !c.target.endsWith("/postings")));
});

// ---------------------------------------------------------------------------------------------- walls

test("login wall: nothing is parsed or saved, a wall event is reported, no interaction", async () => {
  const { deps, calls } = depsFor("login_wall.html", "https://www.linkedin.com/authwall?trk=x");
  const result = await captureCurrentPage(deps);
  assert.equal(result.status, "wall");
  assert.equal(result.wall, "login");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].target, "http://127.0.0.1:8765/api/ingest/v1/events");
  const event = JSON.parse(calls[0].init.body);
  assert.deepEqual(Object.keys(event).sort(), ["at", "evidence", "source", "type", "url", "wall"]);
  assert.equal(event.type, "wall");
  assert.equal(event.source, "linkedin");
  assert.equal(event.url, "https://www.linkedin.com/authwall");
  assert.match(result.message, /sign in/i);
});

test("captcha wall detected from an embedded challenge frame; the page text is not parsed", async () => {
  const { deps, calls } = depsFor("captcha_wall.html", "https://wellfound.com/jobs/3300001-founding-ml-engineer");
  const result = await captureCurrentPage(deps);
  assert.equal(result.status, "wall");
  assert.equal(result.wall, "captcha");
  assert.equal(JSON.parse(calls[0].init.body).wall, "captcha");
  assert.ok(!calls[0].init.body.includes("Machine Learning Engineer"), "page content is not part of the report");
});

test("'verify you are human' interstitial", async () => {
  const { deps } = depsFor("human_check_wall.html", "https://hiring.cafe/job/zZ99yY88xX77");
  const result = await captureCurrentPage(deps);
  assert.equal(result.status, "wall");
  assert.equal(result.wall, "human_check");
});

test("a page with no readable job is reported as extraction_failed, not saved", async () => {
  const { deps, calls } = depsFor("empty_job.html", "https://www.indeed.com/viewjob?jk=0123456789abcdef");
  const result = await captureCurrentPage(deps);
  assert.equal(result.status, "wall");
  assert.equal(result.wall, "extraction_failed");
  assert.equal(JSON.parse(calls[0].init.body).wall, "extraction_failed");
});

test("wall detection works on plain data and the rules are data", () => {
  assert.equal(detectWall({ url: "https://www.linkedin.com/uas/login", title: "", bodyHead: "" }).wall, "login");
  assert.equal(detectWall({ url: "https://secure.indeed.com/auth?x", title: "", bodyHead: "" }).wall, "login");
  assert.equal(detectWall({ url: "https://x.example.com/a", title: "Just a moment...", bodyHead: "" }).wall, "human_check");
  assert.equal(detectWall({ url: "https://x.example.com/a", title: "403 Forbidden", bodyHead: "" }).wall, "blocked");
  assert.equal(detectWall({ url: "https://x.example.com/a", title: "Job", bodyHead: "Please solve the puzzle", resourceHosts: [] }).wall, "captcha");
  assert.equal(detectWall({ url: "https://x.example.com/a", title: "AI Engineer", bodyHead: "We build things", resourceHosts: [] }), null);
  const custom = { urlPatterns: [], titlePatterns: [{ wall: "blocked", pattern: "teapot" }], textPatterns: [], frameAndScriptHosts: [] };
  assert.equal(detectWall({ url: "https://x.example.com/", title: "I am a teapot" }, custom).wall, "blocked");
});

test("a wall report with no token does not call the app", async () => {
  const { deps, calls } = depsFor("login_wall.html", "https://www.linkedin.com/authwall", { token: "" });
  const result = await captureCurrentPage(deps);
  assert.equal(result.status, "wall");
  assert.equal(calls.length, 0);
});

// ---------------------------------------------------------------------------------------------- app answers

for (const [status, body, kind] of [
  [401, {}, "unauthorized"], [403, { errors: ["this source tier is switched off in settings"] }, "forbidden"],
  [413, {}, "too_large"], [422, { errors: ["title: string_too_long"] }, "rejected"], [429, { retry_after: 3 }, "rate_limited"],
]) {
  test(`app answer ${status} is explained, not swallowed`, async () => {
    const { deps } = depsFor("linkedin_jsonld.html", LINKEDIN, { fetchFn: async () => ({ status, json: async () => body }) });
    const result = await captureCurrentPage(deps);
    assert.equal(result.status, "error");
    assert.equal(result.kind, kind);
    assert.ok(result.message.length > 10);
  });
}

test("app not running", async () => {
  const { deps } = depsFor("linkedin_jsonld.html", LINKEDIN, { fetchFn: async () => { throw new TypeError("fetch failed"); } });
  assert.equal((await captureCurrentPage(deps)).kind, "offline");
});

test("duplicate is reported as already saved", async () => {
  const { deps } = depsFor("linkedin_jsonld.html", LINKEDIN, { fetchFn: async () => ({ status: 201, json: async () => ({ status: "duplicate" }) }) });
  const result = await captureCurrentPage(deps);
  assert.equal(result.status, "saved");
  assert.equal(result.kind, "duplicate");
});

test("a missing or malformed token never reaches the network", async () => {
  for (const token of ["", "nope", "jhp_it_short"]) {
    const { deps, calls } = depsFor("linkedin_jsonld.html", LINKEDIN, { token });
    const result = await captureCurrentPage(deps);
    assert.equal(result.kind, "no_token");
    assert.equal(calls.length, 0);
  }
});

// ---------------------------------------------------------------------------------------------- units

test("adapter helpers", () => {
  assert.equal(pickAdapter("https://uk.linkedin.com/jobs/view/1").id, "linkedin");
  assert.equal(pickAdapter("https://notlinkedin.com/jobs").id, "generic");
  assert.equal(pickAdapter("https://linkedin.com.evil.example/jobs").id, "generic");
  assert.equal(pickAdapter("not a url").id, "generic");
  const linkedin = pickAdapter("https://www.linkedin.com/");
  assert.equal(jobIdFromUrl(linkedin, "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4100000005"), "4100000005");
  assert.equal(canonicalPageUrl(linkedin, "https://user:pw@www.linkedin.com/jobs/view/1/"), null);
  assert.equal(canonicalPageUrl(linkedin, "javascript:alert(1)"), null);
});

test("the extraction function is self-contained so Chrome can serialise it", async () => {
  const { extractPage } = await import("../src/extract-page.js");
  const source = extractPage.toString();
  assert.ok(!/\bimport\b|\brequire\(|\bfetch\(|XMLHttpRequest|chrome\.|\.click\(|document\.cookie|localStorage/.test(source));
  const { document } = parseHTML(fixture("empty_job.html"));
  globalThis.document = document;
  globalThis.location = new URL("https://x.example.com/");
  try {
    const out = extractPage({ maxJsonLdBlocks: 1, maxJsonLdChars: 10, maxDescriptionChars: 10, selectors: { title: ["h1["], description: ["p"] } });
    assert.equal(out.fields.description, "Loading...".slice(0, 10), "an invalid selector in the data does not break the read");
  } finally {
    delete globalThis.document;
    delete globalThis.location;
  }
});
