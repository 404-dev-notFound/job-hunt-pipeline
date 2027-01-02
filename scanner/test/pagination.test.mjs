// Boards are read to their end, within bounds, and a short read is never silent. Responses keep the envelope of the real
// boards (the entries come from the shipped seed); the postings in them are fictional. No network.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runScan, validateScanRequest } from "../lib/scan.mjs";
import { LIMITS } from "../lib/scan-limits.mjs";
import { createTransport, MAX_COOLDOWN_WAIT_MS } from "../lib/transport.mjs";
import { fetchJsonWithRetry } from "../vendor/providers/_http.mjs";
import { providers, routedContext, runProvider } from "./helpers/provider-harness.mjs";
import { validateLine } from "./helpers/schema.mjs";

const SEED = JSON.parse(readFileSync(new URL("../../seeds/uae/2026-12-26/sources.json", import.meta.url), "utf8")).sources;
const seedEntry = (name) => SEED.find((row) => row.name.startsWith(name)).config.entry;
const range = (from, to) => Array.from({ length: Math.max(0, to - from) }, (_, i) => from + i);
const httpError = (status, extra = {}) => Object.assign(new Error(`HTTP ${status}`), { status, ...extra });
const tooLarge = () => Object.assign(new Error("too large"), { code: "response_too_large" });
const param = (url, name) => Number(new URL(url).searchParams.get(name) ?? 0);
const tag = (raw) => raw.truncated?.reason ?? null;

/** One source through the real scan loop with canned responses. */
async function scanOne(id, entry, routes, { maxPages, deps = {}, request = {} } = {}) {
  const provider = (await providers()).get(id);
  const calls = [];
  const ctx = { ...routedContext(routes, calls), fetchRaw: async () => ({ status: 404, headers: new Headers(), text: "" }) };
  const transport = { makeContext: () => ctx, withScope: createTransport({ minIntervalMs: 0 }).withScope };
  const lines = [];
  const source = { source_id: 1, provider: id, entry, ...(maxPages ? { max_pages: maxPages } : {}) };
  await runScan(validateScanRequest({ scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources: [source], ...request }),
    { transport, providers: new Map([[id, provider]]), emit: (l) => { lines.push(JSON.parse(l)); }, ...deps });
  for (const l of lines) assert.deepEqual(validateLine(l), []);
  return { result: lines.find((l) => l.type === "source_result"), jobs: lines.filter((l) => l.type === "job"), calls };
}

// ------------------------------------------------------------------ the boards from the bug report

const adecco = (total) => (_url, opts) => {
  const offset = JSON.parse(opts.body).range;
  return { jobs: range(offset, Math.min(offset + 10, total)).map((n) => ({ jobId: `jn-${n}`, jobTitle: `Role ${n}`, jobLocation: "Dubai" })), pagination: { total } };
};

// The two config-driven providers pace themselves at one request per second; a fresh pacer keeps the tests fast.
async function configDriven(id, entry, routes, extra = {}) {
  const { createJsonApiProvider } = await import("../vendor/providers/json-api.mjs");
  const { createHtmlListProvider } = await import("../vendor/providers/html-list.mjs");
  const make = id === "json-api" ? createJsonApiProvider : createHtmlListProvider;
  const provider = make({ robotsGate: async () => ({ allowed: true, code: "robots_allowed", reason: "" }), pacer: (_u, _ms, _c, fn) => fn() });
  const calls = [];
  const raw = await provider.fetch({ provider: id, ...entry }, { ...routedContext(routes, calls), ...extra });
  return { raw, calls };
}

test("json-api: an offset board is read to its total (Adecco: 105 postings, 10 a page)", async () => {
  const { raw, calls } = await configDriven("json-api", seedEntry("Adecco"), [[/adecco\.com\/api/, adecco(105)]]);
  assert.equal(new Set(raw.map((j) => j.url)).size, 105);
  assert.equal(calls.length, 11);
  assert.equal(tag(raw), null);
});

test("json-api: a numbered board is read to its total (TASC: 245 postings, 50 a page)", async () => {
  const page = (url) => ({ jobs: range((param(url, "page") - 1) * 50, Math.min(param(url, "page") * 50, 245)).map((n) => ({ id: `JP-${n}`, job_title: `Role ${n}`, city: "Dubai", country: "UAE" })), total: 245 });
  const { raw, calls } = await configDriven("json-api", seedEntry("TASC"), [[/tascoutsourcing/, page]]);
  assert.equal(raw.length, 245);
  assert.equal(calls.length, 5);
});

test("html-list: pages are followed until one brings nothing new (Kingston Stanley: 75 postings, 12 a page)", async () => {
  const card = (n) => `<div><h2><a href="https://kingstonstanley.com/jobs/role-${n}/">Role ${n}</a></h2><div><div>x</div><div>Dubai</div></div></div>`;
  const page = (url) => {
    const n = Math.min(Number(new URL(url).searchParams.get("sf_paged") ?? 1), 7); // past the end the site repeats the last page
    return `<div class="bh-job-list"><div>${range((n - 1) * 12, Math.min(n * 12, 75)).map(card).join("")}</div></div>`;
  };
  const { raw, calls } = await configDriven("html-list", seedEntry("Kingston Stanley"), [[/kingstonstanley/, page]]);
  assert.equal(raw.length, 75);
  assert.equal(calls.length, 8);
  assert.equal(tag(raw), null);
});

const leverJob = (n) => ({ id: `id-${n}`, text: `Role ${n}`, hostedUrl: `https://jobs.lever.co/acme/${n}`, categories: { location: "Dubai" } });

test("lever: a board of any size comes in one response, and in slices of 100 when it is over the size cap", async () => {
  const entry = { name: "Acme", careers_url: "https://jobs.lever.co/acme" };
  const whole = await runProvider("lever", entry, [[/api\.lever\.co/, range(0, 315).map(leverJob)]]);
  assert.deepEqual([whole.raw.length, whole.calls.length], [315, 1]);
  const sliced = (url) => {
    if (!url.includes("limit=")) throw tooLarge();
    return range(param(url, "skip"), Math.min(param(url, "skip") + param(url, "limit"), 720)).map(leverJob);
  };
  const paged = await runProvider("lever", entry, [[/api\.lever\.co/, sliced]]);
  assert.deepEqual([paged.raw.length, paged.calls.length], [720, 9]);
  assert.equal(paged.raw.leverTruncated, undefined);
});

test("lever: a sliced board keeps the text of recent postings only, so a long one fits in memory", async () => {
  const texts = { descriptionPlain: "x".repeat(5000) };
  const serve = (url) => {
    if (!url.includes("limit=")) throw tooLarge();
    return range(param(url, "skip"), Math.min(param(url, "skip") + 100, 101)).map((n) => ({ ...leverJob(n), ...texts, createdAt: n === 100 ? Date.now() : Date.UTC(2020, 0, 1) }));
  };
  const { result, jobs } = await scanOne("lever", { name: "Acme", slug: "acme" }, [[/api\.lever\.co/, serve]]);
  assert.deepEqual([result.postings_found, result.count, jobs[0].job.descriptionText.length], [101, 1, 5000]);
});

// ------------------------------------------------------------------ paging rules of json-api

const API = { name: "Acme", careers_url: "https://www.example.com/jobs" };
const apiEntry = (pages, extra = {}) => ({ ...API, json_api: { url: "https://www.example.com/api", list: "rows", title: "{t}", link: "https://www.example.com/job/{id}", pages, ...extra } });
const row = (n) => ({ t: `Role ${n}`, id: n });

test("json-api: a source that serves smaller pages than asked has no rows skipped", async () => {
  const serve = (url) => ({ rows: range(param(url, "from"), Math.min(param(url, "from") + 20, 90)).map(row), total: 90 });
  const { raw } = await configDriven("json-api", apiEntry({ in: "query", path: "from", step: 50, size: 50 }, { total: "total" }), [[/example\.com/, serve]]);
  assert.equal(raw.length, 90);
});

test("json-api: has_more false stops at the last page even with a stale total", async () => {
  const entry = apiEntry({ in: "query", path: "page", start: 1, has_more: "has_more", max: 10 }, { total: "total" });
  const serve = (url) => ({ rows: [row(param(url, "page"))], has_more: param(url, "page") < 4, total: 88 });
  const { raw, calls } = await configDriven("json-api", entry, [[/example\.com/, serve]]);
  assert.deepEqual([raw.length, calls.length, tag(raw)], [4, 4, null]);
});

test("json-api: a cursor is followed until it is missing or repeats", async () => {
  const entry = apiEntry({ in: "query", path: "cursor", next: "meta.next" });
  const chain = { "": ["a", 0], a: ["b", 2], b: [null, 4] };
  const serve = (last) => (url) => {
    const [next, from] = chain[new URL(url).searchParams.get("cursor") ?? ""];
    return { rows: [row(from), row(from + 1)], meta: { next: next ?? last } };
  };
  const { raw, calls } = await configDriven("json-api", entry, [[/example\.com/, serve(null)]]);
  assert.equal(raw.length, 6);
  assert.equal(calls[0].url, "https://www.example.com/api", "the first page carries no cursor");
  const looping = await configDriven("json-api", entry, [[/example\.com/, serve("a")]]);
  assert.equal(looping.raw.length, 6);
  assert.equal(looping.calls.length, 3);
  assert.equal(tag(looping.raw), "page-repeat");
});

test("json-api: a source that repeats a page before its own total is reported, and an endless one is stopped", async () => {
  const same = await configDriven("json-api", apiEntry({ in: "query", path: "p" }, { total: "total" }), [[/example\.com/, { rows: [row(1), row(2)], total: 40 }]]);
  assert.deepEqual([same.raw.length, same.calls.length, tag(same.raw)], [2, 2, "page-repeat"]);
  const endless = await configDriven("json-api", apiEntry({ in: "query", path: "p" }), [[/example\.com/, (url) => ({ rows: [row(param(url, "p"))] })]]);
  assert.deepEqual([endless.calls.length, tag(endless.raw)], [100, "cap"]);
  const lowered = await configDriven("json-api", apiEntry({ in: "query", path: "p", max: 4 }), [[/example\.com/, (url) => ({ rows: [row(param(url, "p"))] })]]);
  assert.equal(lowered.calls.length, 4);
});

test("html-list: a second listing URL is walked past a first page that only repeats the first URL", async () => {
  const entry = { name: "Acme", careers_url: "https://www.example.com/a", html_list: { item: "li", urls: ["https://www.example.com/a", "https://www.example.com/b"], pages: { param: "p", start: 2 } } };
  const li = (...ns) => `<ul>${ns.map((n) => `<li><a href="/job/${n}">Role ${n}</a></li>`).join("")}</ul>`;
  const { raw } = await configDriven("html-list", entry, [[/\/a\?p=/, li(1)], [/\/a$/, li(1)], [/\/b\?p=2/, li(2)], [/\/b\?p=/, li(2)], [/\/b$/, li(1)]]);
  assert.deepEqual(raw.map((j) => j.title), ["Role 1", "Role 2"]);
});

test("teamtailor: a full feed page of 100 is followed by the next one", async () => {
  const item = (n) => `<item><title>Role ${n}</title><link>https://acme.teamtailor.com/jobs/${n}</link></item>`;
  const feed = (url) => `<rss><channel>${range(param(url, "offset"), Math.min(param(url, "offset") + 100, 230)).map(item).join("")}</channel></rss>`;
  const entry = { name: "Acme", careers_url: "https://acme.teamtailor.com" };
  const { raw, calls } = await runProvider("teamtailor", entry, [[/jobs\.rss/, feed]]);
  assert.deepEqual([raw.length, calls.length], [230, 3]);
  assert.equal(calls[0].url, "https://acme.teamtailor.com/jobs.rss");
});

// ------------------------------------------------------------------ a page that fails late keeps the earlier ones

const TILE = (n) => `<li class="job-tile job-id-${n} x" data-url="/job/Role-${n}/${n}/"><a class="jobTitle-link" href="/job/x">Role ${n}</a></li>`;
const ARTICLE = (n) => `<article class="article article--result"><h3><a href="https://acme.avature.net/careers/JobDetail/Role/${n}">Role ${n}</a></h3></article>`;
const LATE_FAILURES = {
  amazon: [{ name: "A", amazon: { loc_query: "UAE" } }, (n) => ({ hits: 300, jobs: range(n * 100, n * 100 + 100).map((i) => ({ title: `R${i}`, job_path: `/en/jobs/${i}` })) })],
  oraclecloud: [{ name: "A", careers_url: "https://acme.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1" }, (n) => ({ items: [{ TotalJobsCount: 600, requisitionList: range(n * 200, n * 200 + 200).map((i) => ({ Id: String(i), Title: `R${i}` })) }] })],
  smartrecruiters: [{ name: "A", careers_url: "https://jobs.smartrecruiters.com/acme" }, (n) => ({ totalFound: 300, content: range(n * 100, n * 100 + 100).map((i) => ({ id: String(i), name: `R${i}` })) })],
  eightfold: [{ name: "A", careers_url: "https://acme.eightfold.ai/careers", domain: "acme.example.com" }, (n) => ({ count: 30, positions: range(n * 10, n * 10 + 10).map((i) => ({ id: i, name: `R${i}`, canonicalPositionUrl: `https://acme.eightfold.ai/careers/job/${i}` })) })],
  successfactors: [{ name: "A", careers_url: "https://careers.example.org/search/" }, (n) => range(n * 25, n * 25 + 25).map(TILE).join("")],
  avature: [{ name: "A", careers_url: "https://acme.avature.net/careers/SearchJobs" }, (n) => range(n * 6, n * 6 + 6).map(ARTICLE).join("")],
  teamtailor: [{ name: "A", careers_url: "https://acme.teamtailor.com" }, (n) => `<rss><channel>${range(n * 100, n * 100 + 100).map((i) => `<item><title>R</title><link>https://a.example.com/${i}</link></item>`).join("")}</channel></rss>`],
};

test("oraclecloud: stop on ordered old pages only, never on missing or out-of-order dates", async () => {
  const [entry, page] = LATE_FAILURES.oraclecloud;
  for (const kind of ["ordered", "undated", "unsorted"]) {
    let n = 0;
    const { result, calls } = await scanOne("oraclecloud", entry, [[/./, () => {
      const data = page(n++);
      const rows = data.items[0].requisitionList;
      for (const job of rows) job.PostedDate = "2020-01-01";
      if (kind === "undated") delete rows[0].PostedDate;
      if (kind === "unsorted") rows[1].PostedDate = "2020-01-02";
      return data;
    }]]);
    assert.equal(calls.length, kind === "ordered" ? 2 : 3);
    if (kind === "ordered") assert.equal(result.truncation_reason, "recent-window");
  }
});

test("two 429s stop the source without losing its first page", async () => {
  const [entry, page] = LATE_FAILURES.eightfold;
  let n = 0;
  const { result } = await scanOne("eightfold", entry, [[/./, () => {
    if (n++ > 0) throw httpError(429);
    return page(0);
  }]]);
  assert.equal(n, 3);
  assert.equal(result.truncation_reason, "rate-limited");
  assert.equal(result.postings_found, 10);
});

for (const [id, [entry, page]] of Object.entries(LATE_FAILURES)) {
  test(`${id}: a later page that fails keeps the postings already read and says why`, async () => {
    let n = 0;
    const { result } = await scanOne(id, entry, [[/./, () => { if (n >= 2) throw httpError(403); return page(n++); }]]);
    assert.equal(result.status, "partial", JSON.stringify(result));
    assert.equal(result.truncation_reason, "fetch-error");
    assert.equal(result.pages_read, 2);
    assert.ok(result.postings_found > 0);
  });
}

test("successfactors: the JSON variant reports a locale that broke off half-way, not one that refuses outright", async () => {
  const entry = { name: "A", careers_url: "https://careers.example.org/search/", sfVariant: "csb" };
  const rows = (n) => ({ totalJobs: 30, jobSearchResult: range(n * 10, n * 10 + 10).map((i) => ({ response: { id: i + 1, unifiedStandardTitle: `Role ${i}`, unifiedUrlTitle: `role-${i}` } })) });
  const serve = (failFrom) => (_url, opts) => {
    const { locale, pageNumber } = JSON.parse(opts.body);
    if (locale !== "en_US" || pageNumber >= failFrom) throw httpError(403);
    return rows(pageNumber);
  };
  const whole = await runProvider("successfactors", entry, [[/GET .*search/, "<html></html>"], [/services\/recruiting/, serve(9)]]);
  assert.deepEqual([whole.raw.length, tag(whole.raw)], [30, null]);
  const broken = await runProvider("successfactors", entry, [[/GET .*search/, "<html></html>"], [/services\/recruiting/, serve(2)]]);
  assert.deepEqual([broken.raw.length, tag(broken.raw)], [20, "fetch-error"]);
});

test("radancy: its own posting cap is reported on both transports", async () => {
  const li = (i) => `<li class="search-results-list__item"><a class="search-results-list__job-link" data-job-id="${i}" href="/en/job/dubai/role/1/${i}"><h2>R${i}</h2></a></li>`;
  const entry = { name: "A", careers_url: "https://jobs.example.net/en/search-jobs", max_jobs: 20 };
  let n = 0;
  const html = () => `<section data-total-results="90" data-total-pages="9"><ul>${range(n * 10, n++ * 10 + 10).map(li).join("")}</ul></section>`;
  const json = await runProvider("radancy", entry, [[/./, () => ({ results: html() })]]);
  assert.deepEqual([json.raw.length, tag(json.raw)], [20, "page-cap"]);
  n = 0;
  const page = await runProvider("radancy", entry, [[/\?p=/, html], [/./, () => { throw httpError(404); }]]);
  assert.deepEqual([page.raw.length, tag(page.raw)], [20, "page-cap"]);
});

// ------------------------------------------------------------------ the scan loop

const greenhouseEntry = { name: "Acme", slug: "acme" };
const postings = (n, first_published) => ({ jobs: range(0, n).map((i) => ({ id: i + 1, title: `Role ${i}`, absolute_url: `https://boards.greenhouse.io/acme/jobs/${i + 1}`, first_published })) });
const fakeProvider = (fetch) => ({ providers: new Map([["amazon", { id: "amazon", fetch }]]) });
const pageOf = (n) => ({ title: `Role ${n}`, url: `https://jobs.example.com/${n}`, company: "Acme" });
/** Walks 1000 pages and keeps what it has when a page fails, without saying so. */
const walker = (host = () => "jobs.example.com") => async (_entry, ctx) => {
  const jobs = [];
  for (let n = 0; n < 1000; n++) {
    try { await ctx.fetchJson(`https://${host(n)}/${n}`); } catch { return jobs; }
    jobs.push(pageOf(n));
  }
  return jobs;
};

test("scan: a source is read whole unless the request asks for a probe of so many pages", async () => {
  const seen = [];
  const deps = fakeProvider(async (_e, ctx) => { seen.push(ctx.maxPages); return []; });
  await scanOne("amazon", {}, [], { deps });
  await scanOne("amazon", {}, [], { deps, maxPages: 1 });
  assert.deepEqual(seen, [undefined, 1]);
});

test("scan: the request budgets of a source, a host and the run stop a walk, even when the provider hides it", async () => {
  const cases = [[{}, "request-budget", 150], [{ requestsPerHost: 40 }, "host-budget", 40], [{ requestsPerRun: 30 }, "run-budget", 30]];
  for (const [limits, reason, pages] of cases) {
    const { result, calls } = await scanOne("amazon", {}, [[/./, {}]], { deps: { ...fakeProvider(walker()), limits: { ...LIMITS, ...limits } } });
    assert.deepEqual([result.status, result.truncated, result.truncation_reason, result.pages_read, result.postings_found, calls.length], ["partial", true, reason, pages, pages, pages]);
  }
});

test("scan: tenants of one shared platform spend one host budget", async () => {
  const deps = { ...fakeProvider(walker((n) => `t${n}.teamtailor.com`)), limits: { ...LIMITS, requestsPerHost: 7 } };
  const { result } = await scanOne("amazon", {}, [[/./, {}]], { deps });
  assert.deepEqual([result.truncation_reason, result.pages_read], ["host-budget", 7]);
});

test("scan: a slow board is stopped before its time runs out, so its postings are kept", async () => {
  let t = 0;
  const slow = [[/./, () => { t += 1000; return {}; }]];
  const own = await scanOne("amazon", {}, slow, { deps: { ...fakeProvider(walker()), now: () => t, sourceTimeLimitMs: 100_000 } });
  assert.deepEqual([own.result.status, own.result.truncation_reason, own.jobs.length], ["partial", "time-budget", 80]);
  t = 0;
  const run = await scanOne("amazon", {}, slow, { deps: { ...fakeProvider(walker()), now: () => t }, request: { budget_s: 50 } });
  assert.deepEqual([run.result.truncation_reason, run.jobs.length], ["run-budget", 40]);
});

test("scan: a failed source says whether a limit was the cause", async () => {
  const big = await scanOne("recruitee", { slug: "acme" }, [[/./, () => { throw tooLarge(); }]]);
  assert.deepEqual([big.result.status, big.result.truncated, big.result.truncation_reason], ["blocked", true, "response-too-large"]);
  const gone = await scanOne("recruitee", { slug: "acme" }, [[/./, () => { throw httpError(404); }]]);
  assert.deepEqual([gone.result.status, gone.result.truncated, gone.result.truncation_reason], ["slug_gone", false, undefined]);
  const limited = await scanOne("amazon", {}, [[/./, () => { throw httpError(429); }]], { deps: fakeProvider(async (_e, ctx) => {
    const jobs = [pageOf(1)];
    try { await ctx.fetchJson("https://jobs.example.com/"); } catch { jobs.truncated = { reason: "fetch-error" }; }
    return jobs;
  }) });
  assert.equal(limited.result.truncation_reason, "rate-limited");
});

test("scan: a board whose postings are all older than the window is reachable, not empty", async () => {
  const old = await scanOne("greenhouse", greenhouseEntry, [[/boards-api/, postings(40, "2020-01-01T00:00:00Z")]]);
  assert.deepEqual([old.result.status, old.result.count, old.result.postings_found, old.result.truncated], ["reachable", 0, 40, false]);
  const none = await scanOne("greenhouse", greenhouseEntry, [[/boards-api/, { jobs: [] }]]);
  assert.deepEqual([none.result.status, none.result.postings_found], ["empty", 0]);
});

test("scan: postings over the per-source cap are reported; missing descriptions are not a short read", async () => {
  const capped = await scanOne("greenhouse", greenhouseEntry, [[/boards-api/, postings(12)]], { deps: { limits: { ...LIMITS, postingsPerSource: 10 } } });
  assert.deepEqual([capped.result.truncation_reason, capped.result.postings_found], ["posting-cap", 10]);
  const bare = await scanOne("greenhouse", greenhouseEntry, [[/content=true/, () => { throw tooLarge(); }], [/boards-api/, postings(12)]]);
  assert.deepEqual([bare.result.status, bare.result.truncated, bare.result.postings_found], ["reachable", false, 12]);
});

test("workday: the walk ends at the first page older than the window, and '30+ Days Ago' counts as old", async () => {
  const entry = { name: "Acme", careers_url: "https://acme.wd3.myworkdayjobs.com/Careers" };
  const board = (label) => (_url, opts) => {
    const { offset } = JSON.parse(opts.body);
    return { total: 400, facets: [], jobPostings: range(offset, offset + 20).map((n) => ({ title: `Role ${n}`, externalPath: `/job/Dubai/Role_R${n}`, locationsText: "Dubai", postedOn: offset < 40 ? "Posted Today" : label })) };
  };
  for (const label of ["Posted 13 Days Ago", "Posted 30+ Days Ago"]) {
    const { result, calls } = await scanOne("workday", entry, [[/wday\/cxs/, board(label)]]);
    assert.deepEqual([calls.length, result.count, result.postings_found, result.truncated], [3, 40, 60, false], label);
  }
  const recent = await scanOne("workday", entry, [[/wday\/cxs/, board("Posted 9 Days Ago")]]);
  assert.equal(recent.result.count, 400, "nine days is inside the default ten-day window");
  const undated = await scanOne("workday", entry, [[/wday\/cxs/, board(undefined)]]);
  assert.equal(undated.result.postings_found, 400, "undated postings say nothing about age: read to the end");
});

// ------------------------------------------------------------------ 429 and Retry-After

test("retry: a Retry-After longer than the backoff limit ends the retries instead of asking early", async () => {
  let asked = 0;
  const ctx = { sleep: async () => {}, fetchJson: async () => { asked++; throw httpError(429, { retryAfter: "120" }); } };
  await assert.rejects(fetchJsonWithRetry(ctx, "https://jobs.example.com/"), (e) => e.status === 429);
  assert.equal(asked, 1);
});

test("transport: after a 429 every request to that host waits for Retry-After, or fails at once when that is long", async () => {
  const { withServer, localTransport } = await import("./helpers/cooldown-server.mjs");
  await withServer(async ({ base, state }) => {
    const waits = [];
    let t = 1_000_000;
    const transport = localTransport({ minIntervalMs: 0, now: () => t, sleep: async (ms) => { waits.push(ms); t += ms; } });
    state.retryAfter = "7";
    assert.equal((await transport.exchange(`${base}/limited`)).status, 429);
    assert.equal((await transport.exchange(`${base}/ok`)).status, 200);
    assert.deepEqual(waits, [7000]);
    state.retryAfter = undefined;
    await transport.exchange(`${base}/limited`);
    await transport.exchange(`${base}/ok`);
    assert.deepEqual(waits, [7000, 5000], "5 s when the host names no time");
    state.retryAfter = String(MAX_COOLDOWN_WAIT_MS / 1000 + 1);
    await transport.exchange(`${base}/limited`);
    const before = state.requests;
    await assert.rejects(transport.exchange(`${base}/ok`), (e) => e.status === 429 && e.code === "host_cooldown");
    assert.equal(state.requests, before, "nothing was sent");
    t += MAX_COOLDOWN_WAIT_MS + 1000;
    assert.equal((await transport.exchange(`${base}/ok`)).status, 200);
    await transport.close();
  });
});
