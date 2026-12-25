// Regression: tag limits bound the work on hostile pages, but they counted EVERY tag, so an ordinary page with a big
// menu, or cards with a lot of markup, silently lost real jobs. One test per provider shape that walks tags.
import { test } from "node:test";
import assert from "node:assert/strict";
import { openingTags } from "../lib/safe-html.mjs";
import { parseResults } from "../vendor/providers/radancy.mjs";
import { parseResultsPage } from "../vendor/providers/google.mjs";
import { parseArticles } from "../vendor/providers/avature.mjs";
import { parseTiles } from "../vendor/providers/successfactors.mjs";
import { parseHnPost } from "../vendor/providers/hn-whoishiring.mjs";

const ORIGIN = "https://careers.example.com";
const range = (n) => Array.from({ length: n }, (_, i) => i + 1);
const menu = (n) => "<div><span>menu</span></div>".repeat(Math.ceil(n / 2));
const navLinks = (n) => range(n).map((i) => `<a href="/category/${i}">Category ${i}</a>`).join("");
const titles = (jobs) => jobs.map((j) => j.title);
const expected = (n) => range(n).map((i) => `Engineer ${i}`);

test("openingTags counts only the wanted names toward its limit", () => {
  const html = `${"<b>x</b>".repeat(50)}<a href="1">1</a><A href="2">2</A><abbr>no</abbr><a href="3">3</a>`;
  assert.deepEqual(openingTags(html, { limit: 2, names: ["a"] }).map((t) => t.attrs.trim()), ['href="1"', 'href="2"']);
  assert.equal(openingTags(html, { limit: 2 }).length, 2);
});

test("the default limit covers every tag an 8 KiB card can hold", () => {
  assert.equal(openingTags("<b>".repeat(2730)).length, 2730);
});

const legacyRow = (i, extra = "") => `<li><a href="/job/${i}/x" data-job-id="${i}">${extra}<h2>Engineer ${i}</h2><span class="job-location">Dubai</span></a></li>`;

test("radancy legacy: rows after a page with many earlier tags are all found", () => {
  assert.deepEqual(titles(parseResults(menu(2500) + range(25).map((i) => legacyRow(i)).join(""), ORIGIN)), expected(25));
});

test("radancy legacy: 100 rows of 20 tags each are all found", () => {
  assert.deepEqual(titles(parseResults(range(100).map((i) => legacyRow(i, "<i></i>".repeat(17))).join(""), ORIGIN)), expected(100));
});

test("radancy legacy: links that are not jobs do not use up the job budget", () => {
  const jobs = parseResults(navLinks(2500) + range(25).map((i) => legacyRow(i)).join(""), ORIGIN);
  assert.deepEqual(titles(jobs), expected(25));
  assert.ok(jobs.every((j) => j.location === "Dubai"));
});

test("radancy legacy: at most 400 jobs are read from one page", () => {
  assert.equal(parseResults(range(500).map((i) => legacyRow(i)).join(""), ORIGIN).length, 400);
});

test("radancy modern: a card with a lot of markup before its link keeps the job", () => {
  const card = (i) => `<li class="search-results-list__item">${"<i></i>".repeat(700)}<a class="search-results-list__job-link" href="/job/${i}/1${i}">Engineer ${i}</a></li>`;
  assert.deepEqual(titles(parseResults(range(3).map(card).join(""), ORIGIN)), expected(3));
});

const googleCard = (i, before = "") => `<li>${before}<h3 class="t">Engineer ${i}</h3><p class="l103df">Example | Dubai</p><a href="jobs/results/${1000 + i}-other-words">Learn more</a></li>`;

test("google: cards after a page with many earlier tags are all found", () => {
  assert.deepEqual(titles(parseResultsPage(menu(6000) + range(20).map((i) => googleCard(i)).join(""))), expected(20));
});

test("google: the title survives a lot of markup in front of the card's heading", () => {
  assert.deepEqual(titles(parseResultsPage(googleCard(1, menu(400)))), expected(1));
});

test("avature: a card with a lot of markup before its title keeps the job", () => {
  const card = (i) => `<article class="article article--result">${"<br>".repeat(700)}<h3 class="article__header__text__title"><a class="link" href="${ORIGIN}/careers/JobDetail/Engineer/${i}">Engineer ${i}</a></h3></article>`;
  assert.deepEqual(titles(parseArticles(range(3).map(card).join(""), ORIGIN)), expected(3));
});

test("successfactors: a tile with a lot of markup before its title keeps the job", () => {
  const tile = (i) => `<li class="job-tile job-id-${i}" data-url="/job/Dubai-Engineer-${i}/${i}/">${"<br>".repeat(700)}<a class="jobTitle-link" href="/x">Engineer ${i}</a></li>`;
  assert.deepEqual(titles(parseTiles(range(3).map(tile).join(""), ORIGIN)), expected(3));
});

test("hn: the link after a long formatted comment is still read as a link", () => {
  const text = `Example Corp | Engineer | Dubai | Full-time${"<p>".repeat(2100)}<a href="https://careers.example.com/jobs/7">apply</a>`;
  assert.match(JSON.stringify(parseHnPost({ id: 1, objectID: "1", created_at: "2026-12-01T00:00:00Z", text, comment_text: text })), /careers\.example\.com\/jobs\/7/);
});
