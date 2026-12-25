// Where the text of one posting is found: JSON-LD, the marked element, the vendor's public API, or the page itself.
import { test } from "node:test";
import assert from "node:assert/strict";
import { fetchPosting } from "../lib/fetch-posting.mjs";
import { BoundedPolicyCache } from "../lib/robots.mjs";
import { descriptionRegion, detailApi, tlsFor } from "../lib/posting-detail.mjs";
import { jobFromHtml } from "../lib/html-extract.mjs";
import { fakeTransport } from "./helpers/fake-transport.mjs";
import { validateDef } from "./helpers/schema.mjs";
import * as pages from "./fixtures/detail-pages.mjs";

const html = (text) => ({ status: 200, headers: { "content-type": "text/html" }, text });
const json = (text) => ({ status: 200, headers: { "content-type": "application/json" }, text });
const URL_ = "https://jobs.example.com/job/1";

async function fetched(text) {
  const out = await fetchPosting(URL_, { transport: fakeTransport({ [URL_]: html(text) }) });
  assert.deepEqual(validateDef("FetchPostingResponse", out), []);
  return out;
}

test("SuccessFactors: the marked element is the description, menus and footer are not", async () => {
  const { job, fetch_meta: meta } = await fetched(pages.SUCCESSFACTORS);
  assert.equal(job.title, "Applied Scientist");
  assert.match(job.descriptionText, /^Inception42, a G42 company/);
  assert.match(job.descriptionText, /forward-thinking team\.$/);
  assert.doesNotMatch(job.descriptionText, /Employee Login|Careers Home/);
  assert.ok(job.descriptionHtmlRaw.includes("Overview:"), "the guard needs the markup to see hidden text");
  assert.ok(!job.trust.flags.includes("whole_page"));
  assert.equal(meta.jsonld, false);
});

test("SmartRecruiters: every section of the marked element is kept", async () => {
  const { job } = await fetched(pages.SMARTRECRUITERS);
  for (const part of ["reimagine the way people dine", "Partnerships Manager at TabSquare", "Bachelor's degree"]) assert.ok(job.descriptionText.includes(part), part);
  assert.doesNotMatch(job.descriptionText, /Share this job/);
  assert.equal(job.company, "Delivery Hero");
});

test("a page with nothing marked is returned whole and says so", async () => {
  const { job } = await fetched(pages.PLAIN_PAGE);
  assert.ok(job.trust.flags.includes("whole_page") && job.trust.flags.includes("no_jsonld"));
  assert.match(job.descriptionText, /recruiting an Azure Machine Learning Engineer/);
});

test("complete JSON-LD wins, whatever else is on the page", async () => {
  const { job, fetch_meta: meta } = await fetched(pages.JSONLD_PAGE);
  assert.equal(meta.jsonld, true);
  assert.match(job.descriptionText, /^Discover the Opportunity We're partnering/);
});

test("JSON-LD without an employer, a title or a real description is completed from the page", () => {
  const ld = (extra) => `<script type="application/ld+json">${JSON.stringify({ "@type": "JobPosting", ...extra })}</script>`;
  const noCompany = jobFromHtml(pages.SUCCESSFACTORS.replace("</head>", `${ld({ title: "Applied Scientist", description: "Short." })}</head>`), URL_);
  assert.equal(noCompany.raw.company, "jobs.example.com");
  assert.equal(noCompany.from, "region");
  const noTitle = jobFromHtml(`<html><head><title>Inventory Controller</title>${ld({ description: "x ".repeat(400), hiringOrganization: { name: "Acme" } })}</head></html>`, URL_);
  assert.deepEqual([noTitle.raw.title, noTitle.raw.company, noTitle.from], ["Inventory Controller", "Acme", "jsonld"]);
});

test("Oracle Recruiting Cloud: the text comes from the public requisition resource, robots.txt checked", async () => {
  const transport = fakeTransport({ [pages.ORACLE_API]: json(pages.ORACLE_JSON) });
  const { job, fetch_meta: meta } = await fetchPosting(pages.ORACLE_URL, { transport });
  assert.equal(job.url, pages.ORACLE_URL);
  assert.equal(meta.final_url, pages.ORACLE_URL);
  assert.match(job.descriptionText, /crucial role.*Responsibilities.*optical networks.*Qualifications.*Bachelor's degree.*About the company/s);
  assert.ok(transport.calls.some((u) => u.endsWith("/robots.txt")) && !transport.calls.includes(pages.ORACLE_URL));
});

test("Greenhouse boards: the public job board API is read; a refusal in its robots.txt is honoured", async () => {
  const ok = fakeTransport({ [pages.GREENHOUSE_API]: json(pages.GREENHOUSE_JSON) });
  const { job } = await fetchPosting(pages.GREENHOUSE_URL, { transport: ok });
  assert.equal(job.company, "OKX");
  assert.match(job.descriptionText, /^Who We Are At OKX/);
  const refused = fakeTransport({ "https://boards-api.greenhouse.io/robots.txt": { status: 200, text: "User-agent: *\nDisallow: /v1/\n" }, [pages.GREENHOUSE_API]: json(pages.GREENHOUSE_JSON) });
  await assert.rejects(fetchPosting(pages.GREENHOUSE_URL, { transport: refused }), (e) => e.status === 403 && e.code === "robots_disallowed");
  assert.ok(!refused.calls.includes(pages.GREENHOUSE_API));
});

test("a vendor API that answers something else is an error, never an empty posting", async () => {
  for (const text of ["", "[]", "null", "{\"items\":[]}", "{\"items\":[{\"Title\":\"x\"}]}", "<html>"]) {
    await assert.rejects(fetchPosting(pages.ORACLE_URL, { transport: fakeTransport({ [pages.ORACLE_API]: json(text) }) }), (e) => e.status === 422 && e.code === "unreadable_posting_no_detail", text);
  }
});

test("detail endpoints are built only from well-formed posting URLs, on the vendor's own hosts", () => {
  const o = "https://x.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites";
  for (const url of [
    `${o}/CX_1/jobs`, `${o}/CX_1/job/1%22,siteNumber=2`, `${o}/CX%3B1/job/1`, `${o}/CX_1/job/`, "https://oraclecloud.com.example.net/hcmUI/CandidateExperience/en/sites/CX_1/job/1",
    "https://job-boards.greenhouse.io/okx", "https://job-boards.greenhouse.io/okx/jobs/12a", "https://job-boards.greenhouse.io/a%2Fb/jobs/12", "https://jobs.example.com/okx/jobs/12",
  ]) assert.equal(detailApi(url), null, url);
  assert.equal(detailApi(pages.ORACLE_URL).url, pages.ORACLE_API);
  assert.equal(tlsFor("https://a.wd1.myworkdayjobs.com/x"), "TLSv1.3");
  assert.equal(tlsFor("https://myworkdayjobs.com.example.net/x"), undefined);
});

test("the region ends where its own element ends, also when it is broken", () => {
  assert.equal(descriptionRegion('<div itemprop="description">a<div>b</div><divx></divx>c</div><div>d</div>'), "a<div>b</div><divx></divx>c");
  assert.equal(descriptionRegion('<SPAN CLASS="x jobDescription">a<span>b</span></SPAN>z'), "a<span>b</span>");
  assert.equal(descriptionRegion('<div itemprop="description">never closed <div>'), "never closed <div>");
  for (const none of ["", '<meta itemprop="description" content="teaser">', '<div class="jobdescriptions">x</div>', '<div itemprop="descriptions">x</div>']) assert.equal(descriptionRegion(none), "", none);
});

test("robots.txt is asked once per host across fetches; an unreadable one is asked again", async () => {
  const other = "https://jobs.example.com/job/2";
  const robots = "https://jobs.example.com/robots.txt";
  const routes = { [URL_]: html(pages.SUCCESSFACTORS), [other]: html(pages.PLAIN_PAGE) };
  const transport = fakeTransport(routes);
  const robotsCache = new BoundedPolicyCache();
  await fetchPosting(URL_, { transport, robotsCache });
  await fetchPosting(other, { transport, robotsCache });
  assert.equal(transport.calls.filter((u) => u === robots).length, 1);
  const down = { ...routes, [robots]: { status: 503 } };
  const flaky = fakeTransport(down);
  const cache = new BoundedPolicyCache();
  await assert.rejects(fetchPosting(URL_, { transport: flaky, robotsCache: cache }), (e) => e.code === "robots_unreadable");
  down[robots] = { status: 404 };
  assert.equal((await fetchPosting(URL_, { transport: flaky, robotsCache: cache })).job.title, "Applied Scientist");
});

test("10 MB of hostile markup never holds the event loop", () => {
  const big = (unit) => unit.repeat(Math.ceil((10 * 1024 * 1024) / unit.length));
  const inputs = {
    unclosed: `<div itemprop="description">${big("<div>")}`, reopened: big('<div itemprop="description">'), closers: `<span class="jobdescription">${big("</spanx>")}`,
    lookalikes: `<div itemprop="description">${big("<divx></divx>")}`, bare: big("<"), quotes: big('<div itemprop="'), scripts: big('<script type="application/ld+json">{'),
  };
  for (const [name, input] of Object.entries(inputs)) {
    const t0 = performance.now();
    descriptionRegion(input);
    jobFromHtml(input, URL_);
    const ms = performance.now() - t0;
    assert.ok(ms < 3000, `${name}: ${Math.round(ms)} ms`);
  }
});
