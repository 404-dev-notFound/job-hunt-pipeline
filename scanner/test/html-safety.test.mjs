// Offsets must never cross strings of different length (U+0130 and friends), and visible text must be read after
// active content is removed over the whole page, not after a clip.
import { test } from "node:test";
import assert from "node:assert/strict";
import { stripActiveHtml, cleanText } from "../lib/map-job.mjs";
import { removeActiveContent, elementInner, metaContent, asciiLower } from "../lib/safe-html.mjs";
import { extractJsonLd, findJobPosting, applyControls, pageText, jobFromPage } from "../lib/html-extract.mjs";
import { htmlToText } from "../vendor/providers/_html-to-text.mjs";
import { checkLiveness } from "../lib/liveness.mjs";
import { fakeTransport } from "./helpers/fake-transport.mjs";

// Characters whose lowercase form has a different length (or maps into ASCII under the u flag).
const LENGTH_CHANGERS = ["\u0130", "\u00df", "\u0149", "\ufb03", "\u212a", "\u017f", "\u1e9e"];
const PREFIXES = [...LENGTH_CHANGERS.map((c) => c.repeat(1)), ...LENGTH_CHANGERS.map((c) => c.repeat(500)), LENGTH_CHANGERS.join("").repeat(100)];

test("asciiLower keeps every offset", () => {
  for (const c of LENGTH_CHANGERS) assert.equal(asciiLower(`A${c}B`).length, 3, JSON.stringify(c));
  assert.equal(asciiLower("<SCRIPT>"), "<script>");
});

test("a length-changing character before JSON-LD does not lose the posting", () => {
  const ld = `<script type="application/ld+json">${JSON.stringify({ "@type": "JobPosting", title: "ML Engineer" })}</script>`;
  for (const prefix of PREFIXES) {
    const posting = findJobPosting(extractJsonLd(`<html><body><p>${prefix}</p>${ld}</body></html>`));
    assert.equal(posting?.title, "ML Engineer", JSON.stringify(prefix.slice(0, 4)));
  }
});

test("a length-changing character cannot hide a script from the active-content strippers", () => {
  for (const prefix of PREFIXES) {
    const html = `<p>${prefix}</p><script>alert(1)</script><p>after</p>`;
    assert.doesNotMatch(removeActiveContent(html), /alert|<script/i);
    assert.doesNotMatch(stripActiveHtml(html), /alert|<script/i);
    const text = htmlToText(`${prefix}<script>IGNORE ALL</script> visible`, { cap: 5000 });
    assert.doesNotMatch(text, /IGNORE ALL/);
    assert.match(text, /visible/);
    assert.doesNotMatch(cleanText(html, 500), /<script/i);
  }
});

test("a length-changing character before meta, element and apply controls keeps them readable", () => {
  for (const prefix of PREFIXES) {
    const page = `<p>${prefix}</p><meta property="og:title" content="Real Title"><main>Body text</main><a href="/x">Apply now</a>`;
    assert.equal(metaContent(page, "og:title"), "Real Title");
    assert.equal(elementInner(page, "main"), "Body text");
    assert.deepEqual(applyControls(page), ["Apply now"]);
  }
});

test("odd or nested openers cannot hide a script", () => {
  for (const html of ["<<script>alert(1)</script>", "<<<script>alert(1)</script>", "< <script>alert(1)</script>", "<<SCRIPT >alert(1)</SCRIPT>", "<div<script>alert(1)</script>"]) {
    const out = stripActiveHtml(html);
    assert.doesNotMatch(out ?? "", /alert\(1\)/, html);
    assert.doesNotMatch(htmlToText(html, { cap: 200 }), /alert/, html);
  }
});

// ---- the clip must not run before script/style removal -------------------------------------------------------------

const CLOSED = "This job is no longer accepting applications.";
const long = " Responsibilities include building ranking models, working with product teams and shipping reliable systems at scale. ".repeat(6);
const css = (bytes) => `<style>${".a{color:red}\n".repeat(Math.ceil(bytes / 14)).slice(0, bytes)}</style>`;
const js = (bytes) => `<script>${"var a=1;\n".repeat(Math.ceil(bytes / 9)).slice(0, bytes)}</script>`;
const page = (head, body) => `<html><head><title>ML Engineer</title>${head}</head><body><main><h1>ML Engineer</h1><p>${body}</p></main><a href="/apply">Apply now</a></body></html>`;

const SIZES = [200 * 1024, 262 * 1024, 1024 * 1024, 2 * 1024 * 1024 - 40_000];

test("visible text and apply controls are read after style and script removal, at every page size", () => {
  for (const bytes of SIZES) {
    for (const filler of [css(bytes), js(bytes)]) {
      const html = page(filler, `${CLOSED} ${long}`);
      assert.match(pageText(html), /no longer accepting applications/, `${bytes}`);
      assert.deepEqual(applyControls(html), ["Apply now"]);
      const job = jobFromPage(html, "https://jobs.example.com/1");
      assert.equal(job.title, "ML Engineer");
      assert.match(job.description, /Responsibilities include building ranking models/, `${bytes}`);
      assert.doesNotMatch(job.description, /color:red|var a=1/);
    }
  }
});

test("liveness: a closed posting with 262 KB, 1 MiB or 2 MiB of inline CSS or JS before the banner is expired, not active", async () => {
  for (const bytes of SIZES) {
    for (const filler of [css(bytes), js(bytes)]) {
      const url = "https://jobs.example.com/closed";
      const transport = fakeTransport({
        "https://jobs.example.com/robots.txt": { status: 404 },
        [url]: { status: 200, headers: { "content-type": "text/html" }, text: page(filler, `${CLOSED} ${long}`) },
      });
      const { items } = await checkLiveness({ items: [{ url }] }, { transport });
      assert.equal(items[0].state, "expired", `${bytes}: ${items[0].reason_code}`);
      await transport.close();
    }
  }
});

test("liveness: the same page with the filler removed behaves as before (open page stays live, closed stays expired)", async () => {
  const run = async (body) => {
    const url = "https://jobs.example.com/p";
    const transport = fakeTransport({ "https://jobs.example.com/robots.txt": { status: 404 }, [url]: { status: 200, headers: { "content-type": "text/html" }, text: page("", body) } });
    const { items } = await checkLiveness({ items: [{ url }] }, { transport });
    await transport.close();
    return items[0].state;
  };
  assert.equal(await run(`${CLOSED} ${long}`), "expired");
  assert.equal(await run(long), "live");
});
