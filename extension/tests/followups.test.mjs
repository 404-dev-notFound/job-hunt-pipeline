import { test } from "node:test";
import assert from "node:assert/strict";
import { parseHTML } from "linkedom";
import { captureCurrentPage } from "../src/capture.js";
import { canonicalPageUrl, pickAdapter } from "../src/adapters.js";
import { depsFor } from "./helpers.mjs";

const DESC = "A real job description sentence about building machine learning systems. ".repeat(6);
const jobPage = (extra) => `<html><head><title>ML Engineer - Acme</title></head><body>${extra}<h1>ML Engineer</h1>
  <div class="show-more-less-html__markup">${DESC}</div><a class="topcard__org-name-link">Acme Example</a></body></html>`;

async function capture(html, url) {
  const { deps, calls } = depsFor("empty_job.html", url);
  const { document } = parseHTML(html);
  deps.run = async (_id, func, args) => {
    globalThis.document = document;
    globalThis.location = new URL(url);
    try { return func(...args); } finally { delete globalThis.document; delete globalThis.location; }
  };
  return { result: await captureCurrentPage(deps), calls };
}

const LINKEDIN = "https://www.linkedin.com/jobs/view/4100000001/";

test("a hidden sign-in modal does not turn a readable job page into a login wall", async () => {
  for (const hidden of [
    `<div hidden><input type="password"></div>`,
    `<div style="display: none"><form><input type="password"></form></div>`,
    `<div aria-hidden="true"><input type="password"></div>`,
  ]) {
    const { result, calls } = await capture(jobPage(hidden), LINKEDIN);
    assert.equal(result.status, "saved", hidden);
    assert.ok(calls[0].target.endsWith("/postings"));
  }
});

test("a visible password field is still a login wall", async () => {
  const { result, calls } = await capture(jobPage(`<form><input type="password"></form>`), LINKEDIN);
  assert.equal(result.status, "wall");
  assert.equal(result.wall, "login");
  assert.ok(calls[0].target.endsWith("/events"));
});

test("the real visibility API wins when the browser has it", async () => {
  const { document } = parseHTML(jobPage(`<input type="password" id="pw">`));
  document.getElementById("pw").checkVisibility = () => false;
  const { extractPage } = await import("../src/extract-page.js");
  globalThis.document = document;
  globalThis.location = new URL(LINKEDIN);
  try {
    assert.equal(extractPage({ maxJsonLdBlocks: 1, maxJsonLdChars: 10, maxDescriptionChars: 10, selectors: {} }).hasPasswordField, false);
  } finally {
    delete globalThis.document;
    delete globalThis.location;
  }
});

test("generic sites keep identifying query parameters so different jobs do not collapse into one page", () => {
  const generic = pickAdapter("https://careers.example.org/");
  assert.equal(canonicalPageUrl(generic, "https://careers.example.org/job?id=77&utm_source=x&session=abc#top"), "https://careers.example.org/job?id=77");
  assert.equal(canonicalPageUrl(generic, "https://careers.example.org/view?gh_jid=123456&gh_src=tracking"), "https://careers.example.org/view?gh_jid=123456");
  assert.equal(canonicalPageUrl(generic, "https://careers.example.org/job?JobId=9&trk=1"), "https://careers.example.org/job?JobId=9");
  assert.notEqual(canonicalPageUrl(generic, "https://careers.example.org/job?id=1"), canonicalPageUrl(generic, "https://careers.example.org/job?id=2"));
  assert.equal(canonicalPageUrl(generic, "https://careers.example.org/job?utm_source=x"), "https://careers.example.org/job");
  assert.equal(canonicalPageUrl(generic, "https://careers.example.org/job?id=" + "9".repeat(500)), "https://careers.example.org/job");
});

test("site adapters still drop everything but their own job parameters", () => {
  const linkedin = pickAdapter(LINKEDIN);
  assert.equal(canonicalPageUrl(linkedin, `${LINKEDIN}?trackingId=abc&id=5`), LINKEDIN);
  const indeed = pickAdapter("https://ae.indeed.com/viewjob");
  assert.equal(canonicalPageUrl(indeed, "https://ae.indeed.com/viewjob?jk=0123456789abcdef&from=serp&tk=1"), "https://ae.indeed.com/viewjob?jk=0123456789abcdef");
});

test("an unreachable or redirecting app is described honestly", async () => {
  const { deps } = depsFor("linkedin_jsonld.html", "https://www.linkedin.com/jobs/view/4100000001/", { fetchFn: async () => { throw new TypeError("redirect"); } });
  const result = await captureCurrentPage(deps);
  assert.equal(result.kind, "offline");
  assert.match(result.message, /redirected/);
});
