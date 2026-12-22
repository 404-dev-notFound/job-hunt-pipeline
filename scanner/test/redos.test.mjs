// Regression: hostile markup must never cost more than linear time. Each input is 2 MiB (the transport's body cap)
// and every entry point that takes untrusted text has to finish quickly, because one slow regex freezes the only
// event loop (timeouts, abort timers and /healthz included).
import { test } from "node:test";
import assert from "node:assert/strict";
import { cleanText, toScannerJob, stripActiveHtml } from "../lib/map-job.mjs";
import { stripTags, elementInner, metaContent, removeActiveContent, defuseOpeners } from "../lib/safe-html.mjs";
import { extractJsonLd, jobFromPage, applyControls, pageText, jobFromJsonLd } from "../lib/html-extract.mjs";
import { htmlToText, visibleText } from "../vendor/providers/_html-to-text.mjs";
import { decodeEntities } from "../vendor/providers/_html-entities.mjs";
import { parseArticles, countArticles } from "../vendor/providers/avature.mjs";
import { parseResults } from "../vendor/providers/radancy.mjs";
import { parseTiles } from "../vendor/providers/successfactors.mjs";
import { parseResultsPage } from "../vendor/providers/google.mjs";
import { parseYcPage } from "../vendor/providers/yc-jobs.mjs";
import { parseHnPost } from "../vendor/providers/hn-whoishiring.mjs";
import { parseFeed, resolveRssConfig } from "../vendor/providers/rss.mjs";
import { parseWorkableMarkdown } from "../vendor/providers/workable.mjs";
import { parseTeamtailorFeed } from "../vendor/providers/teamtailor.mjs";

const MiB2 = 2 * 1024 * 1024;
const rep = (unit, bytes = MiB2) => unit.repeat(Math.ceil(bytes / unit.length));
const INPUTS = {
  comment: rep("<!--"),
  anchor: rep("<a "),
  lt: rep("<"),
  meta: rep("<meta x "),
  script: rep("<script>"),
  entity: rep("&#"),
  entityAmp: rep("&a"),
  longAttr: `<div ${"a=".repeat(1000)}"${"x".repeat(MiB2)}`,
  nested: rep("<b>", 300_000) + rep("</b>", 300_000),
  openQuote: rep("<a href='"),
  article: rep('<article class="article article--result"><a href="/JobDetail/x/1">'),
  tile: rep('<li class="job-tile job-id-1 '),
  ld: rep('<script type="application/ld+json">'),
  lowercase: rep("<LI CLASS='SEARCH-RESULTS-LIST__ITEM"),
  spaces: `<${" ".repeat(MiB2)}`,
  dashes: `<!--${"-".repeat(MiB2)}`,
};
const BUDGET_MS = 400; // generous for slow CI: a quadratic scan needs seconds to minutes at this size

function fast(name, fn) {
  for (const [label, input] of Object.entries(INPUTS)) {
    test(`redos: ${name} stays linear on ${label} (2 MiB)`, () => {
      const t0 = performance.now();
      fn(input);
      const took = performance.now() - t0;
      assert.ok(took < BUDGET_MS, `${name}(${label}) took ${Math.round(took)} ms`);
    });
  }
}

fast("cleanText", (x) => cleanText(x, 300));
fast("cleanText multiline", (x) => cleanText(x, 12000, { multiline: true }));
fast("toScannerJob", (x) => toScannerJob({ title: x, url: "https://a.example.com/x", company: x, location: x, description: x, descriptionHtml: x }, {}));
fast("stripActiveHtml", (x) => stripActiveHtml(x));
fast("stripTags", (x) => stripTags(x));
fast("removeActiveContent", (x) => removeActiveContent(x));
fast("defuseOpeners", (x) => defuseOpeners(x));
fast("elementInner", (x) => { elementInner(x, "main"); elementInner(x, "title"); });
fast("metaContent", (x) => metaContent(x, "og:title"));
fast("extractJsonLd", (x) => extractJsonLd(x));
fast("jobFromPage", (x) => jobFromPage(x, "https://a.example.com/x"));
fast("applyControls", (x) => applyControls(x));
fast("pageText", (x) => pageText(x));
fast("htmlToText", (x) => htmlToText(x, { cap: 12000 }));
fast("visibleText", (x) => visibleText(x));
fast("decodeEntities", (x) => decodeEntities(x));
fast("jobFromJsonLd", (x) => jobFromJsonLd({ title: "t", description: x, hiringOrganization: { name: x } }, "https://a.example.com/x"));
fast("avature.parseArticles", (x) => { parseArticles(x, "https://a.example.com"); countArticles(x); });
fast("radancy.parseResults", (x) => parseResults(x, "https://a.example.com"));
fast("successfactors.parseTiles", (x) => parseTiles(x, "https://a.example.com"));
fast("google.parseResultsPage", (x) => parseResultsPage(x));
fast("yc.parseYcPage", (x) => { try { parseYcPage(x); } catch { /* an unreadable page is an error, not a hang */ } });
fast("hn.parseHnPost", (x) => parseHnPost({ id: 1, created_at: "2026-12-01T00:00:00Z", text: x }));
fast("rss.parseFeed", (x) => { try { parseFeed(x, resolveRssConfig({ name: "n", rss: { url: "https://a.example.com/f" } })); } catch { /* not a feed */ } });
fast("workable.parseWorkableMarkdown", (x) => parseWorkableMarkdown(x, "Acme"));
fast("teamtailor.parseTeamtailorFeed", (x) => parseTeamtailorFeed(x, "Acme"));
