// Per-provider hostile shapes at the level of one listing block (card, tile, item, anchor), not just one field.
// Every provider must have an entry here: either `jsonOnly: true` (its response is JSON whose fields the matrix already
// covers) or a list of `{ key, make(n) }` generators; `key` is the response field (or "#text" for a raw body) that
// receives the generated string. A provider without an entry fails test/provider-matrix.test.mjs, so a new provider
// has to say what its hostile blocks look like.

const B = 8000; // roughly one block at the scanner's per-block cap
const fill = (open, body, close, n) => { const one = open + body + close; return one.repeat(Math.max(1, Math.floor(n / one.length))); };
const half = (u, v, extra = "") => u.repeat(Math.floor(B / 2 / u.length)) + v.repeat(Math.floor(B / 2 / v.length)) + extra;
const rep = (u, n) => u.repeat(Math.ceil(n / u.length)).slice(0, n);
const ART = '<article class="article article--result">';

export const BLOCK_SHAPES = {
  avature: [
    { key: "#text", make: (n) => fill(ART, `<a ${half('class="link" ', 'href="/JobDetail/x" ')}>`, "</article>", n) },
    { key: "#text", make: (n) => fill(ART, `<a href="/JobDetail/x/1">t</a><b class="${"location ".repeat(850)}">`, "</article>", n) },
    { key: "#text", make: (n) => fill(ART, `<h3 class="article__header__text__title">${"<a ".repeat(2000)}`, "</article>", n) },
    { key: "#text", make: (n) => fill(ART, `<a href="/JobDetail/x/1">t</a>${"<span class=\"list-item-location\">".repeat(250)}`, "</article>", n) },
  ],
  radancy: [
    { key: "results", make: (n) => fill('<li class="search-results-list__item">', `<a ${half('search-results-list__job-link" ', 'href="a" ')}>`, "</li>", n) },
    { key: "results", make: (n) => fill('<li class="search-results-list__item"><a class="search-results-list__job-link" href="/en/job/dubai/engineer/12345/678901">Engineer</a>', half("__job-info--location", "<span>"), "</li>", n) },
    { key: "results", make: (n) => fill('<a href="/en/job/dubai/engineer/12345/678901" data-job-id="678901"><h2>Eng</h2>', `<b class="${"job-location ".repeat(550)}">`, "</a>", n) },
    { key: "results", make: (n) => rep('<li class="search-results-list__item">', n) },
  ],
  successfactors: [
    { key: "#text", make: (n) => fill('<li class="job-tile job-id-1 " data-url="/job/x/1/">', `<a ${'class="jobTitle-link" '.repeat(300)}>`, "</li>", n) },
    { key: "#text", make: (n) => fill('<li class="job-tile job-id-1 " data-url="/job/x/1/"><a class="jobTitle-link">T</a>', 'id="x-section-city-value">'.repeat(290), "</li>", n) },
  ],
  rss: [
    { key: "#text", make: (n) => rep("<feed ", n) },
    { key: "#text", make: (n) => `<feed${rep(" xmlns", n)}` },
    { key: "#text", make: (n) => `<rss><channel>${rep("<item><title>", n)}` },
    { key: "#text", make: (n) => `<feed xmlns="http://www.w3.org/2005/Atom">${rep("<entry><link ", n)}` },
  ],
  teamtailor: [
    { key: "#text", make: (n) => rep("<item ", n) },
    { key: "#text", make: (n) => `<rss><channel>${rep("<item><title>", n)}` },
    { key: "#text", make: (n) => `<rss><channel>${fill("<item><link>https://a.example.com/x</link>", "<tt:city>".repeat(900), "</item>", n)}` },
  ],
  google: [
    { key: "#text", make: (n) => rep('<a href="jobs/results/1-a" ', n) },
    { key: "#text", make: (n) => fill('<a href="jobs/results/1-a" aria-label="Learn more about X">', "<h3>".repeat(1500), "", n) },
    { key: "#text", make: (n) => fill('<a href="jobs/results/1-a">', '<p class="l103df">'.repeat(400), "", n) },
  ],
  "yc-jobs": [
    { key: "#text", make: (n) => `<div data-page="${rep('{"component":"Waas', n)}` },
    { key: "#text", make: (n) => rep('<div data-page="', n) },
  ],
  "html-list": [
    { key: "#text", make: (n) => fill('<li class="job">', `<a ${'href="/jobs/a" '.repeat(500)}>`, "</li>", n) },
    { key: "#text", make: (n) => rep('<li class="job"><a href=', n) },
  ],
  "hn-whoishiring": [
    { key: "text", make: (n) => `Acme | Engineer | REMOTE | ${rep('<a href="', n)}` },
    { key: "text", make: (n) => `Acme | Engineer | REMOTE | ${rep("<p><a ", n)}` },
  ],
  workable: [{ key: "description", make: (n) => rep("<a ", n) }, { key: "description", make: (n) => rep("<br ", n) }],
  phenom: [{ key: "title", make: (n) => rep("<a ", n) }, { key: "city", make: (n) => rep("<", n) }],
  "json-api": [{ key: "city", make: (n) => `${" ".repeat(n)}x` }, { key: "title", make: (n) => rep(", ", n) }],
  greenhouse: [{ key: "content", make: (n) => rep("&lt;a ", n) }],
  lever: [{ key: "descriptionPlain", make: (n) => rep("<a ", n) }],
  recruitee: [{ key: "description", make: (n) => rep("<a ", n) }],
  smartrecruiters: [{ key: "name", make: (n) => rep("<", n) }],
  ashby: [{ key: "descriptionPlain", make: (n) => rep("<a ", n) }],
  pinpoint: [{ key: "description", make: (n) => rep("<a ", n) }],
  oraclecloud: [{ key: "ShortDescriptionStr", make: (n) => rep("&lt;a ", n) }],
  workday: [{ key: "locationsText", make: (n) => rep("<a ", n) }],
  eightfold: [{ key: "name", make: (n) => rep("<a ", n) }],
  amazon: [{ key: "title", make: (n) => rep("<a ", n) }],
};
