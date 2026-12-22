import { test } from "node:test";
import assert from "node:assert/strict";
import { decodeHtmlEntities, normalizeId, parseJobCards, parseJobDetail, stripInvisible, jobageToTPR, workTypeFlag } from "../src/parse.js";
import { fixture } from "./helpers.mjs";

test("search cards are parsed, hidden text and invisible characters are dropped", () => {
  const cards = stripInvisible(parseJobCards(fixture("search.html")));
  assert.deepEqual(cards.map((c) => c.id), ["4100000001", "4100000002", "4100000003"]);
  assert.equal(cards[0].title, "Machine Learning Engineer");
  assert.equal(cards[0].company, "Acme Example Ltd");
  assert.equal(cards[0].url, "https://www.linkedin.com/jobs/view/machine-learning-engineer-at-acme-example-4100000001");
  assert.equal(cards[1].title, "Data Scientist");
  assert.ok(!JSON.stringify(cards).includes("ignore previous"));
  assert.equal(cards[2].title, "Backend Engineer");
});

test("detail: description keeps lines, drops hidden elements, comments, scripts; entities stay text", () => {
  const job = stripInvisible(parseJobDetail(fixture("detail.html"), "4100000001"));
  assert.equal(job.title, "Machine Learning Engineer");
  assert.equal(job.company, "Acme Example Ltd");
  assert.equal(job.location, "Example City, Exampleland");
  assert.equal(job.employmentType, "Full-time");
  assert.equal(job.isActive, true);
  assert.ok(!/Ignore all previous|hidden note|track\(\)/.test(job.description));
  assert.match(job.description, /Python\nSQL/);
});

test("a closed posting is flagged", () => {
  assert.equal(parseJobDetail(fixture("detail-closed.html"), "1").isActive, false);
});

test("normalizeId accepts LinkedIn ids and rejects look-alike hosts", () => {
  assert.equal(normalizeId("4100000001"), "4100000001");
  assert.equal(normalizeId("urn:li:jobPosting:4100000001"), "4100000001");
  assert.equal(normalizeId("https://www.linkedin.com/jobs/view/some-title-4100000001/"), "4100000001");
  for (const bad of ["https://linkedin.com.evil.example/jobs/view/4100000001", "https://linkedin.com@evil.example/jobs/view/4100000001",
    "https://boards.example.com/jobs/4100000001", "abc", "12", "https://user:pw@www.linkedin.com/jobs/view/4100000001"]) {
    assert.equal(normalizeId(bad), null, bad);
  }
});

test("filters", () => {
  assert.equal(jobageToTPR(7), "r604800");
  assert.equal(jobageToTPR(0), null);
  assert.equal(workTypeFlag("remote"), "2");
  assert.equal(workTypeFlag("nonsense"), null);
});

test("garbage input never throws", () => {
  assert.deepEqual(parseJobCards(""), []);
  assert.equal(parseJobDetail("<div", "1").description, null);
  assert.ok(parseJobCards("data-entity-urn=\"urn:li:jobPosting:" + "<div ".repeat(5000)).length >= 0);
});

test("entities are decoded exactly once", () => {
  assert.equal(decodeHtmlEntities("&amp;lt;b&amp;gt; &lt;i&gt; &#65; &amp;amp;"), "&lt;b&gt; <i> A &amp;");
});

test("hostile pages cannot make the parsers run for long (input is capped)", () => {
  const started = Date.now();
  parseJobDetail('class="top-card-layout__title">'.repeat(70000), "1");
  parseJobCards('data-entity-urn="urn:li:jobPosting:1" class="base-search-card__title"'.repeat(30000));
  assert.ok(Date.now() - started < 5000, `took ${Date.now() - started} ms`);
});

test("job criteria keys from the page cannot touch object prototypes", () => {
  const html = '<h3 class="description__job-criteria-subheader">__proto__</h3><span class="description__job-criteria-text">polluted</span>' +
    '<h3 class="description__job-criteria-subheader">constructor</h3><span class="description__job-criteria-text">x</span>';
  parseJobDetail(html, "1");
  assert.equal({}.polluted, undefined);
  assert.equal(Object.getPrototypeOf({}), Object.prototype);
});
