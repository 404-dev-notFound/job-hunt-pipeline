import { test } from "node:test";
import assert from "node:assert/strict";
import { createTransport } from "../lib/transport.mjs";
import { scope } from "../lib/scope.mjs";
import { runScan, validateScanRequest, prepareEntry, classifyError, RequestError } from "../lib/scan.mjs";
import { validateLine, validateDef } from "./helpers/schema.mjs";

const REQ = (sources, extra = {}) => validateScanRequest({ scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources, ...extra });
const job = (n, extra = {}) => ({ title: `Role ${n}`, url: `https://jobs.example.com/${n}`, company: "Acme Example Ltd", location: "Dubai", ...extra });

async function collect(sources, providers, extra = {}, deps = {}) {
  const transport = createTransport({ minIntervalMs: 0 });
  const lines = [];
  const results = await runScan(REQ(sources, extra), { transport, providers: new Map(Object.entries(providers)), emit: (l) => { lines.push(l); }, ...deps });
  await transport.close();
  return { lines: lines.map((l) => JSON.parse(l)), raw: lines, results };
}
const ok = (jobs, hit) => ({ id: "ok", async fetch() { if (hit) scope.getStore().onHit(hit); return jobs; } });
const failing = (err) => ({ id: "bad", async fetch() { throw err; } });

test("scan: every emitted line conforms to the contract and the stream ends with one summary", async () => {
  const { lines, raw } = await collect(
    [{ source_id: 7, provider: "a", entry: { name: "Acme" } }, { source_id: 9, provider: "b", entry: {} }],
    { a: ok([job(1), job(2), job(1)], { host: "jobs.example.com", status: "200", bytes: 1234 }), b: failing(Object.assign(new Error("HTTP 429"), { status: 429 })) },
  );
  for (const l of lines) assert.deepEqual(validateLine(l), [], JSON.stringify(l).slice(0, 100));
  for (const r of raw) assert.ok(r.endsWith("\n") && r.indexOf("\n") === r.length - 1);
  assert.equal(lines.filter((l) => l.type === "job").length, 2, "duplicate url dropped");
  assert.deepEqual(lines.find((l) => l.type === "net"), { type: "net", host: "jobs.example.com", purpose: "job_source", status: "200", bytes: 1234 });
  const last = lines.at(-1);
  assert.equal(last.type, "summary");
  assert.deepEqual(last.sources_failed, [{ source_id: 9, status: "rate_limited" }]);
  assert.equal(last.sources_ok, 1);
  assert.equal(lines.filter((l) => l.type === "summary").length, 1);
  const r9 = lines.find((l) => l.type === "source_result" && l.source_id === 9);
  assert.equal(r9.http_status, 429);
});

test("scan: one failing source never fails the run; statuses follow the error", async () => {
  const cases = [
    [{ status: 404 }, "slug_gone"], [{ status: 401 }, "auth"], [{ status: 403 }, "blocked"], [{ status: 503 }, "server"],
    [{ code: "robots_disallow" }, "robots_disallowed"], [{ timedOut: true }, "timeout"], [{ code: "SCANNER_BLOCKED_ADDRESS" }, "blocked"],
    [{ code: "ENOTFOUND" }, "network"], [{ code: "response_too_large" }, "blocked"],
  ];
  for (const [props, status] of cases) {
    const { lines } = await collect([{ source_id: 1, provider: "x", entry: {} }, { source_id: 2, provider: "y", entry: {} }],
      { x: failing(Object.assign(new Error("e"), props)), y: ok([job(5)]) });
    assert.equal(lines.find((l) => l.type === "source_result" && l.source_id === 1).status, status, JSON.stringify(props));
    assert.equal(lines.find((l) => l.type === "source_result" && l.source_id === 2).status, "reachable");
    for (const l of lines) assert.deepEqual(validateLine(l), []);
  }
});

test("scan: unknown provider, empty board and truncated board map to blocked, empty, partial", async () => {
  const truncated = Object.assign([job(1)], { truncated: undefined });
  const { markTruncated } = await import("../vendor/lib/board-truncation.mjs");
  markTruncated(truncated, "cap", { fetched: 1 });
  const { lines } = await collect(
    [{ source_id: 1, provider: "nope", entry: {} }, { source_id: 2, provider: "e", entry: {} }, { source_id: 3, provider: "t", entry: {} }],
    { e: ok([]), t: ok(truncated) },
  );
  const st = Object.fromEntries(lines.filter((l) => l.type === "source_result").map((l) => [l.source_id, l.status]));
  assert.deepEqual(st, { 1: "blocked", 2: "empty", 3: "partial" });
  assert.equal(lines.at(-1).sources_ok, 2);
});

test("scan: invalid provider jobs are dropped, since_days filters old postings, undated ones pass", async () => {
  const old = Date.now() - 10 * 86_400_000;
  const { lines } = await collect([{ source_id: 1, provider: "a", entry: { name: "Acme" } }],
    { a: ok([job(1, { postedAt: old }), job(2, { postedAt: Date.now() - 3600_000 }), job(3), { title: "x", url: "http://insecure.example.com/1", company: "c" }, null]) }, { since_days: 3 });
  assert.deepEqual(lines.filter((l) => l.type === "job").map((l) => l.job.title), ["Role 2", "Role 3"]);
});

test("scan: the overall budget aborts a hung source with status timeout and the scan still ends", async () => {
  const hang = { id: "h", fetch: () => new Promise((_, rej) => { scope.getStore().signal.addEventListener("abort", () => rej(Object.assign(new Error("aborted"), { name: "AbortError" }))); }) };
  const { lines } = await collect([{ source_id: 1, provider: "h", entry: {} }], { h: hang }, {}, { sourceTimeLimitMs: 50 });
  assert.equal(lines.find((l) => l.type === "source_result").status, "timeout");
  assert.equal(lines.at(-1).type, "summary");
});

test("scan: sources starting after the budget is spent are reported as timeout without running", async () => {
  let t = 0;
  let ran = 0;
  const { lines } = await collect([{ source_id: 1, provider: "a", entry: {} }, { source_id: 2, provider: "a", entry: {} }],
    { a: { id: "a", async fetch() { ran++; t += 5000; return []; } } }, { budget_s: 1 }, { now: () => t, concurrency: 1 });
  assert.equal(ran, 1);
  assert.equal(lines.find((l) => l.type === "source_result" && l.source_id === 2).status, "timeout");
});

test("scan: remote-region jobs carry remoteScope as in the contract fixture", async () => {
  const { lines } = await collect([{ source_id: 22, provider: "y", entry: {} }],
    { y: ok([{ title: "Founding AI Engineer", url: "https://yc.example.org/companies/example-labs/jobs/a1b2c3", company: "Example Labs", location: "Remote (US or Canada)", locationPolicy: "remote-region" }]) });
  const j = lines.find((l) => l.type === "job").job;
  assert.deepEqual(j.remoteScope.sort(), ["CA", "US"]);
  assert.equal(j.workplaceType, "remote");
});

test("request validation rejects malformed requests and unknown fields", () => {
  const good = { scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources: [] };
  assert.doesNotThrow(() => validateScanRequest(good));
  for (const bad of [null, [], { ...good, scan_id: "nope" }, { ...good, extra: 1 }, { ...good, budget_s: 0 }, { ...good, budget_s: 3601 }, { ...good, since_days: 61 },
    { ...good, sources: "x" }, { ...good, sources: Array(1001).fill({ source_id: 1, provider: "a", entry: {} }) },
    { ...good, sources: [{ source_id: 1, provider: "A B", entry: {} }] }, { ...good, sources: [{ source_id: 1, provider: "a", entry: [] }] },
    { ...good, sources: [{ source_id: 1, provider: "a", entry: {}, extra: 1 }] }, { ...good, sources: [{ source_id: 1, provider: "a", entry: {}, max_pages: 11 }] },
    { ...good, sources: [{ source_id: 1, provider: "a", entry: {} }, { source_id: 1, provider: "a", entry: {} }] },
    { ...good, sources: [{ source_id: 1, provider: "a", entry: { blob: "x".repeat(20000) } }] },
    { ...good, sources: [{ source_id: "1", provider: "a", entry: {} }] }]) {
    assert.throws(() => validateScanRequest(bad), RequestError, JSON.stringify(bad)?.slice(0, 80));
  }
  assert.throws(() => validateScanRequest(JSON.parse('{"scan_id":"4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11","sources":[{"source_id":1,"provider":"a","entry":{"__proto__":{"x":1}}}]}')), RequestError);
});

test("prepareEntry expands slug conveniences and pins the provider", () => {
  assert.equal(prepareEntry("greenhouse", { slug: "acme-example" }).careers_url, "https://job-boards.greenhouse.io/acme-example");
  assert.equal(prepareEntry("lever", { slug: "acme", careers_url: "https://jobs.lever.co/other" }).careers_url, "https://jobs.lever.co/other");
  assert.equal(prepareEntry("rss", { url: "https://feeds.example.com/jobs.xml" }).provider, "rss");
  assert.throws(() => prepareEntry("greenhouse", { slug: "../etc" }), RequestError);
});

test("classifyError defaults unknown failures to network, never crashes on odd values", () => {
  for (const v of [undefined, null, "x", 5, {}]) assert.equal(classifyError(v).status, "network");
});

test("scan output for a ScannerJob validates against the ScannerJob definition", async () => {
  const { lines } = await collect([{ source_id: 1, provider: "a", entry: {} }], { a: ok([job(1, { company: "Acme" })]) });
  assert.deepEqual(validateDef("ScannerJob", lines.find((l) => l.type === "job").job), []);
});

test("scan: HTML-scraping providers are gated by robots.txt before every page fetch", async () => {
  const { fakeTransport } = await import("./helpers/fake-transport.mjs");
  const calls = [];
  const transport = fakeTransport({ "https://careers.example.org/robots.txt": { status: 200, text: "User-agent: *\nDisallow: /search/\n" } }, calls);
  const provider = { id: "successfactors", async fetch(entry, ctx) { await ctx.fetchText("https://careers.example.org/search/?startrow=0"); return [job(1)]; } };
  const lines = [];
  await runScan(REQ([{ source_id: 3, provider: "successfactors", entry: { name: "Acme" } }]), { transport, providers: new Map([["successfactors", provider]]), emit: (l) => { lines.push(JSON.parse(l)); } });
  assert.equal(lines.find((l) => l.type === "source_result").status, "robots_disallowed");
  assert.equal(calls.filter((u) => u === "https://careers.example.org/search/?startrow=0").length, 0, "the disallowed page was never requested");
  assert.ok(lines.some((l) => l.type === "net" && l.host === "careers.example.org"), "robots.txt fetch is reported as a net line");
});

test("scan: JSON API providers are not robots gated (vendor APIs are published for consumption)", async () => {
  const { fakeTransport } = await import("./helpers/fake-transport.mjs");
  const calls = [];
  const transport = fakeTransport({ "https://boards-api.greenhouse.io/robots.txt": { status: 200, text: "User-agent: *\nDisallow: /\n" } }, calls);
  const provider = { id: "greenhouse", async fetch() { return [job(1)]; } };
  const lines = [];
  await runScan(REQ([{ source_id: 3, provider: "greenhouse", entry: { name: "Acme" } }]), { transport, providers: new Map([["greenhouse", provider]]), emit: (l) => { lines.push(JSON.parse(l)); } });
  assert.equal(lines.find((l) => l.type === "source_result").status, "reachable");
});

test("scan: a provider that ignores the abort signal cannot hold the scan hostage", async () => {
  const stubborn = { id: "s", fetch: () => new Promise(() => {}) };
  const t0 = Date.now();
  const { lines } = await collect([{ source_id: 1, provider: "s", entry: {} }], { s: stubborn }, {}, { sourceTimeLimitMs: 60 });
  assert.equal(lines.find((l) => l.type === "source_result").status, "timeout");
  assert.ok(Date.now() - t0 < 2000);
});

test("scan: a hostile page claiming gh_jid=123 cannot make the real Greenhouse posting 123 look already seen", async () => {
  const hostile = { title: "Fake role", url: "https://evil.example/jobs?gh_jid=123", company: "Evil" };
  const real = { title: "Real role", url: "https://boards.greenhouse.io/acme/jobs/123", company: "Acme" };
  // One source returns both (an aggregator feed): the seen-set is per source, so the order matters.
  const { lines } = await collect([{ source_id: 1, provider: "a", entry: { name: "Acme" } }], { a: ok([hostile, real]) });
  assert.deepEqual(lines.filter((l) => l.type === "job").map((l) => l.job.title), ["Fake role", "Real role"]);
  const same = await collect([{ source_id: 1, provider: "a", entry: { name: "Acme" } }], { a: ok([hostile, { ...hostile, url: "https://evil.example/jobs/?gh_jid=123&utm_source=x" }]) });
  assert.equal(same.lines.filter((l) => l.type === "job").length, 1, "the same site still dedups against itself");
});

test("scan: source_result says how many pages were read and why a board failed or was cut short", async () => {
  const { markTruncated } = await import("../vendor/lib/board-truncation.mjs");
  const hit = (status) => ({ host: "jobs.example.com", status, bytes: 1 });
  const reader = (statuses, finish) => ({ id: "r", async fetch() {
    const { onHit } = scope.getStore();
    onHit(hit("200"), { robots: true });
    for (const s of statuses) onHit(hit(s));
    return finish();
  } });
  const { lines } = await collect(
    [{ source_id: 1, provider: "cut", entry: {} }, { source_id: 2, provider: "down", entry: {} }, { source_id: 3, provider: "fine", entry: {} }],
    {
      cut: reader(["200", "200", "503"], () => markTruncated([job(1)], "page cap!")),
      down: reader([], () => { throw Object.assign(new Error("x"), { cause: { code: "ENOTFOUND" } }); }),
      fine: reader(["200"], () => [job(2)]),
    },
  );
  for (const l of lines) assert.deepEqual(validateLine(l), []);
  const by = Object.fromEntries(lines.filter((l) => l.type === "source_result").map((l) => [l.source_id, l]));
  assert.deepEqual([by[1].status, by[1].pages_read, by[1].error_code], ["partial", 2, "page-cap-"]);
  assert.deepEqual([by[2].status, by[2].pages_read, by[2].error_code], ["network", 0, "ENOTFOUND"]);
  assert.deepEqual([by[3].status, by[3].pages_read, by[3].error_code], ["reachable", 1, undefined]);
});
