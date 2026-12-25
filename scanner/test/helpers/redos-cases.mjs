// Shared by test/redos.test.mjs: hostile 2 MiB inputs and every untrusted-text entry point.
import { cleanText, toScannerJob, stripActiveHtml } from "../../lib/map-job.mjs";
import { stripTags, elementInner, metaContent, removeActiveContent, defuseOpeners } from "../../lib/safe-html.mjs";
import { extractJsonLd, jobFromHtml, jobFromPage, applyControls, pageText, jobFromJsonLd } from "../../lib/html-extract.mjs";
import { descriptionRegion } from "../../lib/posting-detail.mjs";
import { htmlToText, visibleText } from "../../vendor/providers/_html-to-text.mjs";
import { decodeEntities } from "../../vendor/providers/_html-entities.mjs";
import { parseArticles, countArticles } from "../../vendor/providers/avature.mjs";
import { parseResults } from "../../vendor/providers/radancy.mjs";
import { parseTiles } from "../../vendor/providers/successfactors.mjs";
import { parseResultsPage } from "../../vendor/providers/google.mjs";
import { parseYcPage } from "../../vendor/providers/yc-jobs.mjs";
import { parseHnPost } from "../../vendor/providers/hn-whoishiring.mjs";
import { parseFeed, resolveRssConfig } from "../../vendor/providers/rss.mjs";
import { parseListingPage, resolveHtmlListConfig } from "../../vendor/providers/html-list.mjs";
import { parseEmbedAppData } from "../../vendor/providers/ashby.mjs";
import { parseHtml } from "../../vendor/providers/_html-select.mjs";
import { cleanCsbLocation } from "../../vendor/providers/successfactors.mjs";
import { renderTemplate, sanitizeField } from "../../vendor/providers/_generic-source.mjs";
import { jobLocation } from "../../vendor/providers/phenom.mjs";
import { parseWorkableMarkdown } from "../../vendor/providers/workable.mjs";
import { parseTeamtailorFeed } from "../../vendor/providers/teamtailor.mjs";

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
  feed: rep("<feed "),
  xmlns: `<feed${rep(" xmlns")}`,
  classLink: rep('<a class="link" href="/JobDetail/x" '),
  region: rep('<div itemprop="description">'),
  jobLink: rep('<a search-results-list__job-link" href="a" '),
};
export { INPUTS };
export const CASES = [
  ["cleanText", (x) => cleanText(x, 300)],
  ["cleanText multiline", (x) => cleanText(x, 12000, { multiline: true })],
  ["toScannerJob", (x) => toScannerJob({ title: x, url: "https://a.example.com/x", company: x, location: x, description: x, descriptionHtml: x }, {})],
  ["stripActiveHtml", (x) => stripActiveHtml(x)],
  ["stripTags", (x) => stripTags(x)],
  ["removeActiveContent", (x) => removeActiveContent(x)],
  ["defuseOpeners", (x) => defuseOpeners(x)],
  ["elementInner", (x) => { elementInner(x, "main"); elementInner(x, "title"); }],
  ["metaContent", (x) => metaContent(x, "og:title")],
  ["extractJsonLd", (x) => extractJsonLd(x)],
  ["jobFromPage", (x) => jobFromPage(x, "https://a.example.com/x")],
  ["jobFromHtml", (x) => jobFromHtml(x, "https://a.example.com/x")],
  ["descriptionRegion", (x) => { descriptionRegion(x); descriptionRegion(`<div itemprop="description">${x}`); }],
  ["applyControls", (x) => applyControls(x)],
  ["pageText", (x) => pageText(x)],
  ["htmlToText", (x) => htmlToText(x, { cap: 12000 })],
  ["visibleText", (x) => visibleText(x)],
  ["decodeEntities", (x) => decodeEntities(x)],
  ["jobFromJsonLd", (x) => jobFromJsonLd({ title: "t", description: x, hiringOrganization: { name: x } }, "https://a.example.com/x")],
  ["avature.parseArticles", (x) => { parseArticles(x, "https://a.example.com"); countArticles(x); }],
  ["radancy.parseResults", (x) => parseResults(x, "https://a.example.com")],
  ["successfactors.parseTiles", (x) => parseTiles(x, "https://a.example.com")],
  ["google.parseResultsPage", (x) => parseResultsPage(x)],
  ["yc.parseYcPage", (x) => { try { parseYcPage(x); } catch { /* an unreadable page is an error, not a hang */ } }],
  ["hn.parseHnPost", (x) => parseHnPost({ id: 1, created_at: "2026-12-01T00:00:00Z", text: x })],
  ["rss.parseFeed", (x) => { try { parseFeed(x, resolveRssConfig({ name: "n", rss: { url: "https://a.example.com/f" } })); } catch { /* not a feed */ } }],
  ["workable.parseWorkableMarkdown", (x) => parseWorkableMarkdown(x, "Acme")],
  ["teamtailor.parseTeamtailorFeed", (x) => parseTeamtailorFeed(x, "Acme")],
  ["html-select.parseHtml", (x) => parseHtml(x)],
  ["html-list.parseListingPage", (x) => { try { parseListingPage(x, resolveHtmlListConfig({ name: "n", careers_url: "https://www.example.org/jobs", html_list: { item: "li.job", title: "a", link_pattern: "/jobs/" } })); } catch { /* a markup change is an error, not a hang */ } }],
  ["ashby.parseEmbedAppData", (x) => { try { parseEmbedAppData(x); } catch { /* not an embed page */ } }],
  ["successfactors.cleanCsbLocation", (x) => cleanCsbLocation([x, x])],
  ["generic.renderTemplate", (x) => { renderTemplate("{a}, {b}", { a: x, b: x }); renderTemplate("{a}", { a: x }); }],
  ["generic.sanitizeField", (x) => sanitizeField(x, 200)],
  ["phenom.jobLocation", (x) => jobLocation({ location: x })]
];
