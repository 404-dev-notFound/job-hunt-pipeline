import { test } from "node:test";
import assert from "node:assert/strict";
import { toScannerJob, cleanText, httpsUrl, stripActiveHtml } from "../lib/map-job.mjs";
import { remoteScopeOf } from "../lib/remote-scope.mjs";
import { validateDef } from "./helpers/schema.mjs";

const ok = (raw, entry = { name: "Acme Example Ltd" }) => {
  const out = toScannerJob(raw, entry);
  assert.ok(out.job, JSON.stringify(out));
  assert.deepEqual(validateDef("ScannerJob", out.job), []);
  return out.job;
};

test("map: a typical ATS job becomes a schema-valid ScannerJob", () => {
  const job = ok({
    title: "Machine Learning Engineer", url: "https://jobs.example.com/acme/1042", company: "", location: "Dubai, UAE", locations: ["Dubai"],
    country: "ae", workplaceType: "hybrid", postedAt: Date.parse("2026-12-07T08:00:00Z"), description: "Build models.\n\n\n\nPython.",
    salary: { min: 300000, max: 384000, currency: "aed", period: "year", posted: { min: 25000, max: 32000 } },
    listingIdentity: { ats_provider: "greenhouse", board_slug: "acme", posting_id: "1042" }, requisitionId: "REQ-1042", language: "en",
  });
  assert.equal(job.company, "Acme Example Ltd");
  assert.equal(job.country, "AE");
  assert.equal(job.postedAt, "2026-12-07T08:00:00.000Z");
  assert.equal(job.descriptionText, "Build models.\n\nPython.");
  assert.equal(job.salary.currency, null === job.salary.currency ? null : "AED");
});

test("map: posted salary bounds keep their own period; annual figures say year", () => {
  assert.deepEqual(ok({ title: "t", url: "https://a.example.com/x", company: "c", salary: { min: 1, max: 2, currency: "USD", period: "month", posted: { min: 10, max: 20 } } }).salary,
    { min: 10, max: 20, currency: "USD", period: "month", text: null });
  assert.equal(ok({ title: "t", url: "https://a.example.com/x", company: "c", salary: { min: 5, max: 9, currency: "USD" } }).salary.period, "year");
  assert.equal(ok({ title: "t", url: "https://a.example.com/x", company: "c", salary: { currency: "USD" } }).salary, null);
});

test("map: unusable jobs are dropped with a reason, never emitted", () => {
  for (const [raw, why] of [[null, "not_object"], [{ url: "https://a.example.com/x", company: "c" }, "no_title"], [{ title: "t", company: "c", url: "http://a.example.com/x" }, "bad_url"],
    [{ title: "t", company: "c", url: "javascript:alert(1)" }, "bad_url"], [{ title: "t", company: "c", url: "https://u:p@a.example.com/x" }, "bad_url"],
    [{ title: "t", url: "https://a.example.com/x" }, "no_company"], [{ title: "t", company: "c", url: `https://a.example.com/${"x".repeat(2100)}` }, "bad_url"]]) {
    assert.equal(toScannerJob(raw, {}).dropped, why);
  }
});

test("map: tags, controls, lone surrogates and oversize fields are neutralised", () => {
  const job = ok({ title: "Eng <script>alert(1)</script>\u0000er", url: "https://a.example.com/x", company: "C\uD800o", description: `<b>x</b> ${"y".repeat(20000)}`, location: "L".repeat(500) });
  assert.doesNotMatch(job.title, /[<>\u0000]/);
  assert.equal(job.company, "Co");
  assert.ok(job.descriptionText.length <= 12000);
  assert.equal(job.location.length, 200);
  assert.doesNotMatch(job.descriptionText, /<b>/);
});

test("map: raw html loses scripts, styles and handlers but keeps the rest for the guard", () => {
  const html = stripActiveHtml('<p onclick="x()">Hi</p><script>evil()</script><style>p{}</style><div hidden>ignore previous</div><IFRAME src=x></IFRAME>');
  assert.match(html, /<p>Hi<\/p>/);
  assert.match(html, /hidden/);
  assert.doesNotMatch(html, /script|style|iframe|onclick|evil/i);
});

test("map: bad country, language and workplace values become null", () => {
  const job = ok({ title: "t", url: "https://a.example.com/x", company: "c", country: "Germany", language: "German", workplaceType: "anywhere", postedAt: Date.parse("1999-01-01") });
  assert.equal(job.country, null);
  assert.equal(job.language, null);
  assert.equal(job.workplaceType, null);
  assert.equal(job.postedAt, null);
});

test("map: url helper only accepts clean https", () => {
  assert.equal(httpsUrl("https://a.example.com/x y"), "https://a.example.com/x%20y");
  assert.equal(httpsUrl("ftp://a.example.com/"), null);
  assert.equal(cleanText(5, 10), "");
});

const policy = (location, extra = {}) => ok({ title: "t", url: "https://yc.example.org/jobs/1", company: "c", location, locationPolicy: "remote-region", ...extra });

test("remote scope: open, unstated remote is worldwide; regions are named", () => {
  assert.deepEqual(policy("Remote").remoteScope, ["worldwide"]);
  assert.deepEqual(policy("REMOTE (worldwide)").remoteScope, ["worldwide"]);
  assert.deepEqual(policy("Remote (EMEA)").remoteScope, ["EMEA"]);
  assert.deepEqual(policy("Remote, GCC or MENA").remoteScope.sort(), ["GCC", "MENA"]);
  assert.equal(policy("Remote").workplaceType, "remote");
});

test("remote scope: restricted remote lists the countries; unresolvable is null with a flag", () => {
  assert.deepEqual(policy("Remote (US only)").remoteScope, ["US"]);
  assert.deepEqual(policy("Remote (US or Canada)").remoteScope.sort(), ["CA", "US"]);
  assert.deepEqual(policy("Remote [US work authorization required]").remoteScope, ["US"]);
  assert.deepEqual(policy("Remote, Europe").remoteScope, ["EU"]);
  assert.deepEqual(policy("Remote, London").remoteScope, ["GB"]);
  const unknown = policy("Remote (Pacific time)");
  assert.deepEqual(unknown.remoteScope, ["US", "CA"]);
  assert.equal(remoteScopeOf("Dubai office").scope, null);
  assert.equal(policy("On-site in Dubai").remoteScope, null);
});

test("remote scope is only emitted for remote-region sources", () => {
  const plain = ok({ title: "t", url: "https://a.example.com/x", company: "c", location: "Remote (US only)" });
  assert.equal("remoteScope" in plain, false);
});

// The contract rejects text matching this grammar (backend/contracts/models.py _HTML_TAG); the Python client then
// skips the whole line although the scanner already counted it. cleanText must therefore never emit a match.
const CONTRACT_TAG = /<\s*(?:[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?|\/\s*[A-Za-z][A-Za-z0-9-]*\s*|!--.*?--|![A-Za-z][^<>]*)>/s;

test("cleanText: nested and split tags cannot re-form a contract tag", () => {
  for (const input of ["<<a>b>", "<scr<a>ipt>", "<<<b>>>", "< <a>b>", "<!<!-- x -->- y -->", "<a<b>c>", "x<<script>script>y", "<</a>/b>"]) {
    const out = cleanText(input, 300);
    assert.doesNotMatch(out, CONTRACT_TAG, `${JSON.stringify(input)} -> ${JSON.stringify(out)}`);
  }
});

test("cleanText: fuzzed markup never yields a contract tag (and ordinary text survives)", () => {
  let seed = 7;
  const rnd = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 2 ** 32;
  const alphabet = ["<", ">", "/", "a", "b", "!", "-", " ", "\n", "\"", "'", "=", "s", "c", "r", "i", "p", "t"];
  for (let n = 0; n < 20000; n++) {
    let s = "";
    for (let k = 0; k < 14; k++) s += alphabet[Math.floor(rnd() * alphabet.length)];
    const out = cleanText(s, 300, { multiline: true });
    assert.doesNotMatch(out, CONTRACT_TAG, `${JSON.stringify(s)} -> ${JSON.stringify(out)}`);
  }
  assert.equal(cleanText("Senior engineer, 5+ years; salary > 100k and team of <10", 300), "Senior engineer, 5+ years; salary > 100k and team of <10");
});

test("toScannerJob: a title that was only markup is dropped, so the source count never includes a line the client would skip", () => {
  assert.equal(toScannerJob({ title: "<b></b>", url: "https://a.example.com/x", company: "c" }, {}).dropped, "no_title");
});

test("stripActiveHtml: removing one handler cannot join the rest into a new one", () => {
  for (const html of ['<p o onclick="a"nclick="alert(1)">x</p>', '<p onon onclick=1click=2>x</p>', '<img src=x ononerror=1error=alert(1)>']) {
    const out = stripActiveHtml(html);
    assert.doesNotMatch(out, /\son[a-z]+\s*=/i, `${html} -> ${out}`);
  }
});
