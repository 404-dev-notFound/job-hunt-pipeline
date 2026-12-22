import { test } from "node:test";
import assert from "node:assert/strict";
import { acceptableUrl, asText, plain } from "../src/normalize.js";
import { captureCurrentPage } from "../src/capture.js";
import { depsFor } from "./helpers.mjs";

// The server rejects any text that contains something shaped like an HTML tag (contracts PlainText).
const TAG = /<\s*(?:[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?|\/\s*[A-Za-z][A-Za-z0-9-]*\s*|!--[\s\S]*?--|![A-Za-z][^<>]*)>/;

test("tag-like text is neutralised until nothing tag-like is left, however it is nested", () => {
  for (const input of ["<a <b>>", "<<script>script>x<</script>/script>", "<!-- <b> -->", "x <p onclick='1'>y</p>", "a < b and c > d", "<<<<<a>>>>>"]) {
    assert.ok(!TAG.test(plain(input, 1000)), JSON.stringify(plain(input, 1000)));
  }
  const started = Date.now();
  const deep = plain("<a ".repeat(20000) + ">".repeat(20000), 60000);
  assert.ok(!TAG.test(deep));
  assert.ok(Date.now() - started < 3000, "pathological nesting stays fast");
  assert.equal(plain("2 < 3 and 5 > 4", 100), "2 < 3 and 5 > 4", "plain comparisons are left alone");
});

test("the url helper matches the server's rule", () => {
  assert.ok(acceptableUrl("https://jobs.example.com/apply?x=1"));
  assert.ok(!acceptableUrl("http://jobs.example.com/"));
  assert.ok(!acceptableUrl("https://jobs.example.com/a b"));
  assert.ok(!acceptableUrl("https://" + "a".repeat(2100) + ".com/"));
  assert.ok(!acceptableUrl("https://user@jobs.example.com/"));
  assert.ok(!acceptableUrl(null));
});

test("object-valued JSON-LD fields never become '[object Object]'", () => {
  assert.equal(asText({ name: "Acme" }), "Acme");
  assert.equal(asText({ "@type": "X" }), "");
  assert.equal(asText(["a"]), "");
});

function pageWithJsonLd(job, url = "https://www.linkedin.com/jobs/view/4100000001/") {
  const desc = "We are hiring a machine learning engineer to build ranking models. ".repeat(6);
  const block = JSON.stringify({ "@type": "JobPosting", title: "ML Engineer", description: desc, hiringOrganization: { name: "Acme Example" }, ...job });
  return { html: `<html><head><title>t</title><script type="application/ld+json">${block.replace(/<\//g, "<\\/")}</script></head><body></body></html>`, url };
}

import { parseHTML } from "linkedom";

async function capture(html, url, fetchFn) {
  const { deps, calls } = depsFor("empty_job.html", url, { fetchFn });
  const { document } = parseHTML(html);
  deps.run = async (_id, func, args) => {
    globalThis.document = document;
    globalThis.location = new URL(url);
    try { return func(...args); } finally { delete globalThis.document; delete globalThis.location; }
  };
  const result = await captureCurrentPage(deps);
  return { result, calls };
}

test("an apply url the server would reject is dropped, not sent (the posting still saves)", async () => {
  for (const bad of ["https://jobs.example.com/a b", "http://jobs.example.com/x", "https://" + "a".repeat(2100) + ".example.com/", "javascript:alert(1)"]) {
    const { html, url } = pageWithJsonLd({ url: bad });
    const { result, calls } = await capture(html, url);
    assert.equal(result.status, "saved", bad);
    assert.equal(JSON.parse(calls[0].init.body).apply_url, null);
  }
  const { html, url } = pageWithJsonLd({ url: "https://jobs.example.com/apply/1" });
  assert.equal(JSON.parse((await capture(html, url)).calls[0].init.body).apply_url, "https://jobs.example.com/apply/1");
});

test("a page url the server would reject is refused, not sent", async () => {
  const { html } = pageWithJsonLd({});
  const long = "https://jobs.example.com/" + "a".repeat(2100);
  const { result, calls } = await capture(html, long);
  assert.notEqual(result.status, "saved");
  assert.ok(calls.every((c) => !c.target.endsWith("/postings")));
});

test("a JSON-LD title that is an object does not become '[object Object]'", async () => {
  const { html, url } = pageWithJsonLd({ title: { "@type": "Thing" } });
  const { calls } = await capture(html, url);
  const sent = calls.map((c) => c.init.body).join("");
  assert.ok(!sent.includes("[object Object]"));
});

test("literal tag text in a description is sent as plain text", async () => {
  const { html, url } = pageWithJsonLd({ description: "&lt;script&gt;steal()&lt;/script&gt; " + "Real description text goes here. ".repeat(10) });
  const { calls } = await capture(html, url);
  const body = JSON.parse(calls[0].init.body);
  assert.ok(!TAG.test(body.description_text));
  assert.match(body.description_text, /steal\(\)/);
});

test("size caps: description at 60000, title at 300, company at 200, and an oversized JSON-LD block is ignored", async () => {
  const huge = "word ".repeat(30000);
  const { html, url } = pageWithJsonLd({ description: huge, title: "T".repeat(1000), hiringOrganization: { name: "C".repeat(1000) } });
  const body = JSON.parse((await capture(html, url)).calls[0].init.body);
  assert.ok(body.description_text.length <= 60000 && body.title.length <= 300 && body.company.length <= 200);
  const big = pageWithJsonLd({ description: "x".repeat(300000) });
  const { result } = await capture(big.html, big.url);
  assert.notEqual(result.status, "saved", "a 300 KB JSON-LD block is over the extraction cap and is not trusted");
});

test("the request never follows redirects", async () => {
  const { html, url } = pageWithJsonLd({});
  const { calls } = await capture(html, url);
  assert.equal(calls[0].init.redirect, "error");
  assert.equal(calls[0].init.credentials, "omit");
  assert.equal(calls[0].init.cache, "no-store");
});

test("form field values on the page are never read", async () => {
  const canary = "CANARY-SECRET-VALUE";
  const html = `<html><head><title>Sign up</title></head><body><h1>ML Engineer</h1>
    <input type="text" value="${canary}"><textarea>${canary}</textarea><input type="password" value="${canary}" hidden>
    <div id="job-details">${"A real job description sentence about machine learning. ".repeat(8)}</div></body></html>`;
  const { calls } = await capture(html, "https://www.linkedin.com/jobs/view/4100000001/");
  assert.ok(calls.length >= 1);
  assert.ok(!calls.map((c) => c.init.body).join("").includes(canary));
});
