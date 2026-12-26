// What a source's result says about it: robots.txt before every request to a careers site, "no answer" apart from "no", and
// "nothing recent" apart from "no openings". Plus the listing shapes that used to read as an empty board.
import { test } from "node:test";
import assert from "node:assert/strict";
import { classifyError, runScan, validateScanRequest } from "../lib/scan.mjs";
import { contentTypeAllowed } from "../lib/transport.mjs";
import { assertRobotsAllowed } from "../vendor/providers/_generic-source.mjs";
import { attrOf, parseHtml, parseSelector, selectAll } from "../vendor/providers/_html-select.mjs";
import { parseSearchRows, parseTiles } from "../vendor/providers/successfactors.mjs";
import { resolveJsonApiConfig } from "../vendor/providers/json-api.mjs";
import { fakeTransport } from "./helpers/fake-transport.mjs";
import { providers, runProvider } from "./helpers/provider-harness.mjs";

const DAY = 86_400_000;
const ORIGIN = "https://careers.example.com";

async function scanWith(jobs) {
  const lines = [];
  const request = validateScanRequest({ scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", since_days: 3, sources: [{ source_id: 1, provider: "a", entry: { name: "Acme" } }] });
  await runScan(request, { transport: fakeTransport({}, []), providers: new Map([["a", { id: "a", fetch: async () => jobs }]]), emit: (l) => { lines.push(JSON.parse(l)); } });
  return lines.find((l) => l.type === "source_result");
}
const posting = (n, ageDays) => ({ title: `Engineer ${n}`, url: `${ORIGIN}/job/${n}`, company: "Acme", postedAt: Date.now() - ageDays * DAY });

test("a board with only older openings is reachable with nothing new; only a board without openings is empty", async () => {
  assert.deepEqual([(await scanWith([posting(1, 20), posting(2, 40)])).status, (await scanWith([posting(1, 20)])).count], ["reachable", 0]);
  assert.equal((await scanWith([])).status, "empty");
  assert.equal((await scanWith([posting(1, 1), posting(2, 40)])).count, 1);
});

test("a robots.txt that cannot be read right now is a network problem; one that says no, or refuses, is a no", async () => {
  const status = (robotsCode) => classifyError(Object.assign(new Error("x"), { code: "robots_disallow", robotsCode })).status;
  for (const code of ["robots_timeout", "robots_fetch_error", "robots_unresolvable", "robots_http_error"]) assert.equal(status(code), "network", code);
  for (const code of ["robots_disallowed", "robots_forbidden", "robots_not_robots_txt", undefined]) assert.equal(status(code), "robots_disallowed", String(code));
  const err = await assertRobotsAllowed(ORIGIN, async () => ({ allowed: false, code: "robots_timeout", reason: "slow" })).catch((e) => e);
  assert.deepEqual([err.code, err.robotsCode], ["robots_disallow", "robots_timeout"]);
});

test("a careers site's own JSON is robots gated like its pages", async () => {
  const calls = [];
  const transport = fakeTransport({ [`${ORIGIN}/robots.txt`]: { status: 200, text: "User-agent: *\nDisallow: /services/\n" } }, calls);
  const provider = { id: "successfactors", fetch: async (_e, ctx) => ctx.fetchJson(`${ORIGIN}/services/recruiting/v1/jobs`, { method: "POST" }) };
  const lines = [];
  const request = validateScanRequest({ scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources: [{ source_id: 1, provider: "successfactors", entry: {} }] });
  await runScan(request, { transport, providers: new Map([["successfactors", provider]]), emit: (l) => { lines.push(JSON.parse(l)); } });
  assert.equal(lines.find((l) => l.type === "source_result").status, "robots_disallowed");
  assert.ok(!calls.some((u) => String(u).includes("/services/")), "never requested");
});

test("a content-type header sent twice is still that content type", () => {
  assert.ok(contentTypeAllowed("text/plain, text/plain"));
  assert.ok(!contentTypeAllowed("image/png, text/plain"));
});

test("a stray quote inside a tag does not swallow the rest of the page", () => {
  const root = parseHtml(`<a href="/x"" class="nav">Home</a><a title='it "is"' data-x = "a>b" href="/jobs/1">Job</a>`);
  assert.deepEqual(selectAll(root, parseSelector("a")).map((a) => attrOf(a, "href")), ["/x", "/jobs/1"]);
});

test("json-api may send the time zone header some boards insist on, and still no other", () => {
  const entry = (headers) => ({ name: "Acme", careers_url: ORIGIN, json_api: { url: `${ORIGIN}/api`, title: "{t}", link: "{u}", headers } });
  assert.equal(resolveJsonApiConfig(entry({ tz: "GMT+04:00" })).headers.tz, "GMT+04:00");
  assert.throws(() => resolveJsonApiConfig(entry({ cookie: "a=b" })), /not allowed/);
});

// ── SuccessFactors: the public search page ───────────────────────────────────
const row = (id, title = `Engineer ${id}`, place = "Dubai, AE") => `<tr class="data-row"><td class="colTitle"><span class="jobTitle hidden-phone"><a href="/job/Dubai-Engineer-&amp;-Co/${id}/" class="jobTitle-link">${title}</a></span>
<span class="jobLocation visible-phone"><span class="jobLocation"> ${place} </span></span></td><td><span class="jobDate">Dec 21, 2026 </span></td></tr>`;
const table = (...ids) => `<table><tbody>${ids.map((i) => row(i)).join("")}</tbody></table>`;
const SHELL = "<!DOCTYPE html>";
const range = (from, n) => Array.from({ length: n }, (_, i) => from + i);
const sf = (routes, entry = {}, opts = {}) => runProvider("successfactors", { name: "Acme", careers_url: `${ORIGIN}/`, ...entry }, routes, opts);

test("successfactors: rows of the search table are read with place and date; foreign or broken links are not", () => {
  const [job] = parseSearchRows(row(7), ORIGIN);
  assert.deepEqual(job, { id: "7", title: "Engineer 7", url: `${ORIGIN}/job/Dubai-Engineer-&-Co/7/`, location: "Dubai, AE", postedAt: Date.UTC(2026, 11, 21) });
  const bad = (href) => parseSearchRows(`<tr class="data-row"><a class="jobTitle-link" href="${href}">X</a></tr>`, ORIGIN);
  for (const href of ["//evil.example/job/1/", "https://evil.example/job/1/", "/job/no-id/", ""]) assert.deepEqual(bad(href), [], href);
  assert.equal(parseSearchRows(row(1).replace("Dec 21, 2026", "soon"), ORIGIN)[0].postedAt, undefined);
});

test("successfactors: an empty tile answer falls back to the search page, page by page", async () => {
  const { raw, calls } = await sf([[/tile-search-results/, SHELL], [/search\/\?q=&startrow=25/, table(...range(26, 5))], [/search\/\?q=$/, table(...range(1, 25))]]);
  assert.equal(raw.length, 30);
  assert.ok(!raw.truncated && !calls.some((c) => c.method === "POST"));
});

test("successfactors: a place in careers_url is searched for directly, and its answer stands", async () => {
  const entry = { careers_url: `${ORIGIN}/search/?q=&locationsearch=AE` };
  const found = await sf([[/search\/\?q=&locationsearch=AE&startrow=2/, table()], [/search\/\?q=&locationsearch=AE$/, table(1, 2)]], entry);
  assert.equal(found.raw.length, 2);
  const none = await sf([[/search\//, table()]], entry);
  assert.deepEqual([none.raw.length, none.calls.length], [0, 1], "no opening there: no other request");
});

test("successfactors: the search page stops at the page cap and says so", async () => {
  let next = 0;
  const { raw } = await sf([[/tile-search-results/, SHELL], [/search\//, () => table(...range((next += 25), 25))]], {}, { maxPages: 2 });
  assert.equal(raw.length, 50);
  assert.equal(raw.truncated.reason, "page-cap");
});

test("successfactors: a list only a script can load is a robots answer when robots.txt closes the API, not an empty board", async () => {
  const refuse = Object.assign(new Error("robots.txt disallows"), { code: "robots_disallow", robotsCode: "robots_disallowed" });
  const routes = [[/tile-search-results/, SHELL], [/^GET .*search/, "<script src='/js/searchResultsUnify.js'></script>"], [/services/, refuse]];
  await assert.rejects(sf(routes), (e) => classifyError(e).status === "robots_disallowed");
});

test("successfactors: a tile over 8 KB is a posting too", () => {
  const tile = `<li class="job-tile job-id-5" data-url="/job/Abu-Dhabi-Engineer/5/"><a class="jobTitle-link" href="#">Engineer</a>${"<div class='pad'>x</div>".repeat(500)}</li>`;
  assert.ok(tile.length > 9000);
  assert.equal(parseTiles(tile, ORIGIN).length, 1);
});

test("recruitee: the feed may be larger than the default body limit", async () => {
  const provider = (await providers()).get("recruitee");
  let limit = 0;
  await provider.fetch({ name: "Acme", careers_url: "https://acme.recruitee.com" }, { fetchJson: async (_u, o) => { limit = o.maxBytes; return { offers: [] }; } });
  assert.ok(limit > 6_000_000);
});
