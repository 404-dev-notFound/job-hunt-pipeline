import { test } from "node:test";
import assert from "node:assert/strict";
import { createScanner } from "../service.mjs";
import { scope } from "../lib/scope.mjs";
import { fakeTransport } from "./helpers/fake-transport.mjs";
import { validateLine, validateDef, validate, schema } from "./helpers/schema.mjs";

const TOKEN = "c".repeat(64);
const H = { "x-scanner-token": TOKEN, "content-type": "application/json" };
const ROBOTS_OK = { status: 200, text: "User-agent: *\nDisallow: /private\n" };

async function withService(routes, providers, fn) {
  const transport = fakeTransport(routes);
  const server = createScanner(Buffer.from(TOKEN), { transport, providers: new Map(Object.entries(providers)) });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  try { await fn(`http://127.0.0.1:${server.address().port}`, transport); } finally {
    server.closeAllConnections?.();
    await new Promise((r) => server.close(r));
  }
}
const post = (base, path, body, headers = H) => fetch(`${base}${path}`, { method: "POST", headers, body: typeof body === "string" ? body : JSON.stringify(body) });

const ldPage = (extra = "") => `<html><head><title>x</title><script type="application/ld+json">${JSON.stringify({
  "@context": "https://schema.org", "@type": "JobPosting", title: "Machine Learning Engineer", description: "<p>Build models.</p><script>x()</script>",
  datePosted: "2026-12-07", validThrough: "2027-01-31T00:00:00Z", identifier: { "@type": "PropertyValue", value: "REQ-1" },
  hiringOrganization: { "@type": "Organization", name: "Acme Example Ltd" },
  jobLocation: { "@type": "Place", address: { addressLocality: "Dubai", addressCountry: "AE" } },
  baseSalary: { currency: "AED", value: { minValue: 25000, maxValue: 32000, unitText: "MONTH" } },
}).replaceAll("</", "<\\/")}</script></head><body>${extra}</body></html>`;

test("contract: token is required on every /v1 route and healthz is open", async () => {
  await withService({}, {}, async (base) => {
    assert.equal((await fetch(`${base}/healthz`)).status, 200);
    for (const [method, path] of [["GET", "/v1/providers"], ["POST", "/v1/scan"], ["POST", "/v1/fetch-posting"], ["POST", "/v1/liveness"]]) {
      assert.equal((await fetch(`${base}${path}`, { method })).status, 401, path);
      assert.equal((await fetch(`${base}${path}`, { method, headers: { "x-scanner-token": "d".repeat(64) } })).status, 401, path);
    }
  });
});

test("contract: GET /v1/providers lists the vendored providers with the contract shape", async () => {
  const transport = fakeTransport({});
  const server = createScanner(Buffer.from(TOKEN), { transport });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const res = await fetch(`http://127.0.0.1:${server.address().port}/v1/providers`, { headers: { "x-scanner-token": TOKEN } });
  const list = await res.json();
  server.closeAllConnections?.();
  await new Promise((r) => server.close(r));
  assert.ok(list.length >= 22);
  for (const p of list) assert.deepEqual(validateDef("ProviderInfo", p), []);
  const ids = list.map((p) => p.id);
  for (const id of ["greenhouse", "lever", "ashby", "workday", "rss", "json-api", "html-list", "hn-whoishiring", "yc-jobs"]) assert.ok(ids.includes(id), id);
  assert.ok(!ids.includes("workatastartup"), "workatastartup is never scraped");
});

test("contract: POST /v1/scan streams schema-valid NDJSON ending in a summary", async () => {
  const provider = { id: "p", async fetch() { scope.getStore().onHit({ host: "jobs.example.com", status: "200", bytes: 10 }); return [{ title: "ML Engineer", url: "https://jobs.example.com/1", company: "Acme", location: "Dubai" }]; } };
  await withService({}, { p: provider }, async (base) => {
    const res = await post(base, "/v1/scan", { scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources: [{ source_id: 7, provider: "p", entry: { name: "Acme" } }] });
    assert.equal(res.status, 200);
    assert.match(res.headers.get("content-type"), /application\/x-ndjson/);
    const lines = (await res.text()).trim().split("\n").map((l) => JSON.parse(l));
    for (const l of lines) assert.deepEqual(validateLine(l), []);
    assert.deepEqual(lines.map((l) => l.type), ["net", "job", "source_result", "summary"]);
  });
});

test("contract: malformed and oversized requests are refused without running anything", async () => {
  await withService({}, {}, async (base) => {
    assert.equal((await post(base, "/v1/scan", "{not json")).status, 400);
    assert.equal((await post(base, "/v1/scan", { scan_id: "x", sources: [] })).status, 422);
    assert.equal((await post(base, "/v1/scan", "{}", { "x-scanner-token": TOKEN })).status, 415);
    // The server answers 413 from the declared length and drops the connection, so a client that is still
    // uploading may see the reset before the status: both mean "refused without reading the body".
    const oversized = await post(base, "/v1/scan", JSON.stringify({ pad: "x".repeat(5 * 1024 * 1024) })).then((r) => r.status, () => "reset");
    assert.ok(oversized === 413 || oversized === "reset", String(oversized));
    assert.equal((await post(base, "/v1/fetch-posting", { url: "https://a.example.com/", extra: 1 })).status, 422);
    assert.equal((await post(base, "/v1/liveness", { items: Array(201).fill({ url: "https://a.example.com/x" }) })).status, 422);
    assert.equal((await fetch(`${base}/v1/scan`, { method: "GET", headers: { "x-scanner-token": TOKEN } })).status, 405);
  });
});

test("contract: fetch-posting returns a schema-valid response from JSON-LD, with host-only hits", async () => {
  const url = "https://jobs.example.com/acme/openings/1042";
  await withService({ "https://jobs.example.com/robots.txt": ROBOTS_OK, [url]: { status: 200, headers: { "content-type": "text/html" }, text: ldPage() } }, {}, async (base) => {
    const res = await post(base, "/v1/fetch-posting", { url });
    assert.equal(res.status, 200);
    const body = await res.json();
    assert.deepEqual(validateDef("FetchPostingResponse", body), []);
    assert.equal(body.fetch_meta.robots, "allowed");
    assert.equal(body.fetch_meta.jsonld, true);
    assert.equal(body.job.company, "Acme Example Ltd");
    assert.equal(body.job.country, null);
    assert.equal(body.job.closesAt, "2027-01-31T00:00:00.000Z");
    assert.equal(body.job.salary.period, "month");
    assert.doesNotMatch(body.job.descriptionHtmlRaw ?? "", /script/i);
    assert.deepEqual(body.fetch_meta.hosts.map((h) => h.host), ["jobs.example.com", "jobs.example.com"]);
  });
});

test("contract: fetch-posting honours robots, refuses private targets, and falls back to page text", async () => {
  const blocked = "https://jobs.example.com/private/1";
  const plain = "https://careers.example.net/role";
  await withService({
    "https://jobs.example.com/robots.txt": ROBOTS_OK,
    "https://careers.example.net/robots.txt": { status: 404 },
    [plain]: { status: 200, headers: { "content-type": "text/html" }, text: "<html><head><title>Data Engineer</title></head><body><main><p>We hire data engineers.</p></main></body></html>" },
  }, {}, async (base, transport) => {
    const r1 = await post(base, "/v1/fetch-posting", { url: blocked });
    assert.equal(r1.status, 403);
    const b1 = await r1.json();
    assert.equal(b1.error, "robots_disallowed");
    assert.equal(b1.fetch_meta.robots, "disallowed");
    assert.equal(transport.calls.filter((u) => u === blocked).length, 0, "a disallowed page is never fetched");
    for (const u of ["https://127.0.0.1/x", "https://localhost/x", "https://host.docker.internal/x", "http://jobs.example.com/x", "https://api/x"]) {
      assert.equal((await post(base, "/v1/fetch-posting", { url: u })).status, 400, u);
    }
    const r2 = await post(base, "/v1/fetch-posting", { url: plain });
    const b2 = await r2.json();
    assert.equal(r2.status, 200);
    assert.deepEqual(validateDef("FetchPostingResponse", b2), []);
    assert.equal(b2.fetch_meta.jsonld, false);
    assert.ok(b2.job.trust.flags.includes("no_jsonld"));
  });
});

test("contract: liveness is expired only on explicit evidence; everything else is uncertain or live", async () => {
  const live = "https://jobs.example.com/live";
  const gone = "https://jobs.example.com/gone";
  const closed = "https://jobs.example.com/closed";
  const err500 = "https://jobs.example.com/err";
  const limited = "https://jobs.example.com/limited";
  const robotsBlocked = "https://jobs.example.com/private/x";
  const body = (t) => `<html><body><h1>ML Engineer</h1><p>${t}</p><a href="/apply">Apply now</a></body></html>`;
  const long = " Responsibilities include building and evaluating ranking models, working with product teams, mentoring engineers and shipping reliable systems at scale. ".repeat(6);
  await withService({
    "https://jobs.example.com/robots.txt": ROBOTS_OK,
    [live]: { status: 200, headers: { "content-type": "text/html" }, text: body(long) },
    [closed]: { status: 200, headers: { "content-type": "text/html" }, text: body(`This job is no longer available.${long}`) },
    [gone]: { status: 404 }, [err500]: { status: 503 }, [limited]: { status: 429 },
    "https://boards-api.greenhouse.io/v1/boards/acme/jobs/1": { status: 404 },
    "https://boards-api.greenhouse.io/v1/boards/acme/jobs/2": { status: 200, text: "{}" },
  }, {}, async (base) => {
    const items = [
      { url: live }, { url: closed }, { url: gone }, { url: err500 }, { url: limited }, { url: robotsBlocked }, { url: "https://127.0.0.1/x" },
      { url: "https://jobs.example.com/a1", provider: "greenhouse", listingIdentity: { ats_provider: "greenhouse", board_slug: "acme", posting_id: "1" } },
      { url: "https://jobs.example.com/a2", provider: "greenhouse", listingIdentity: { ats_provider: "greenhouse", board_slug: "acme", posting_id: "2" } },
    ];
    const res = await post(base, "/v1/liveness", { items });
    assert.equal(res.status, 200);
    const out = await res.json();
    assert.deepEqual(validateDef("LivenessResponse", out), []);
    const state = Object.fromEntries(out.items.map((i) => [i.url, `${i.state}:${i.reason_code}`]));
    assert.match(state[live], /^live:/);
    assert.match(state[closed], /^expired:/);
    assert.equal(state[gone], "expired:http_404");
    assert.equal(state[err500], "uncertain:http_503");
    assert.equal(state[limited], "uncertain:rate_limited");
    assert.equal(state[robotsBlocked], "uncertain:robots_disallowed");
    assert.equal(state["https://127.0.0.1/x"], "uncertain:blocked_url");
    assert.equal(state["https://jobs.example.com/a1"], "expired:ats_not_found");
    assert.equal(state["https://jobs.example.com/a2"], "live:ats_listed");
    assert.equal(out.items.length, items.length);
  });
});

test("contract: the validator itself rejects a mutated scanner line", () => {
  assert.notDeepEqual(validate({ type: "summary", sources_ok: -1, sources_failed: [], elapsed_s: 1 }, schema.$defs.ScannerLine), []);
});

test("contract: a redirect to a host whose robots.txt disallows the path is never fetched (fetch-posting and liveness)", async () => {
  const start = "https://jobs.example.com/go/1";
  const target = "https://other.example.net/private/role";
  const routes = {
    "https://jobs.example.com/robots.txt": { status: 404 },
    [start]: { status: 302, headers: { location: target } },
    "https://other.example.net/robots.txt": { status: 200, text: "User-agent: *\nDisallow: /private\n" },
    [target]: { status: 200, headers: { "content-type": "text/html" }, text: "<html><body>secret</body></html>" },
  };
  await withService(routes, {}, async (base, transport) => {
    const res = await post(base, "/v1/fetch-posting", { url: start });
    assert.equal(res.status, 403);
    assert.equal((await res.json()).error, "robots_disallowed");
    const live = await (await post(base, "/v1/liveness", { items: [{ url: start }] })).json();
    assert.equal(live.items[0].state, "uncertain");
    assert.equal(live.items[0].reason_code, "robots_disallowed");
    assert.equal(transport.calls.filter((u) => u === target).length, 0);
  });
});

test("contract: a redirect that downgrades to http or points at a private host is refused", async () => {
  const start = "https://jobs.example.com/go/2";
  for (const location of ["http://jobs.example.com/x", "https://127.0.0.1/admin", "https://169.254.169.254/latest", "https://localhost/x"]) {
    await withService({ "https://jobs.example.com/robots.txt": { status: 404 }, [start]: { status: 302, headers: { location } } }, {}, async (base) => {
      assert.equal((await post(base, "/v1/fetch-posting", { url: start })).status, 400, location);
      const live = await (await post(base, "/v1/liveness", { items: [{ url: start }] })).json();
      assert.equal(live.items[0].state, "uncertain", location);
    });
  }
});

test("contract: /healthz keeps answering while hostile 2 MiB pages are processed by fetch-posting and liveness", async () => {
  const hostile = ["<!--", "<a ", "<", "<meta x ", "<script>", "&#"];
  const routes = { "https://jobs.example.com/robots.txt": { status: 404 } };
  for (const [i, unit] of hostile.entries()) {
    routes[`https://jobs.example.com/p${i}`] = { status: 200, headers: { "content-type": "text/html" }, text: unit.repeat(Math.ceil((2 * 1024 * 1024) / unit.length)) };
  }
  await withService(routes, {}, async (base) => {
    let worstHealthMs = 0;
    const pending = new Set();
    const ticker = setInterval(() => {
      const t0 = performance.now();
      const probe = fetch(`${base}/healthz`).then((res) => {
        assert.equal(res.status, 200);
        worstHealthMs = Math.max(worstHealthMs, performance.now() - t0);
      });
      pending.add(probe);
      probe.finally(() => pending.delete(probe)).catch(() => {});
    }, 25);
    const started = performance.now();
    for (let i = 0; i < hostile.length; i++) {
      await post(base, "/v1/fetch-posting", { url: `https://jobs.example.com/p${i}` });
    }
    await post(base, "/v1/liveness", { items: hostile.map((_, i) => ({ url: `https://jobs.example.com/p${i}` })) });
    clearInterval(ticker);
    await Promise.all([...pending]);
    assert.ok(performance.now() - started < 20_000, "hostile pages are processed in bounded time");
    assert.ok(worstHealthMs < 1000, `/healthz was delayed ${Math.round(worstHealthMs)} ms`);
  });
});

test("contract: a hostile Workable description (400 KB of '<a ') goes through /v1/scan end to end without freezing /healthz", async () => {
  const hostile = "<a ".repeat(Math.ceil((400 * 1024) / 3));
  const routes = {
    "https://apply.workable.com/api/v1/widget/accounts/acme-example?details=true": {
      status: 200, headers: { "content-type": "application/json" },
      text: JSON.stringify({ jobs: [{ title: "Analytics Engineer", shortcode: "ABC123", shortlink: "https://apply.workable.com/j/ABC123", url: "https://apply.workable.com/j/ABC123", city: "Dubai", country: "United Arab Emirates", published_on: new Date().toISOString().slice(0, 10), description: hostile }] }),
    },
  };
  const transport = fakeTransport(routes);
  const server = createScanner(Buffer.from(TOKEN), { transport });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  let worst = 0;
  const pending = new Set();
  const ticker = setInterval(() => {
    const t0 = performance.now();
    const probe = fetch(`${base}/healthz`).then(() => { worst = Math.max(worst, performance.now() - t0); }, () => {});
    pending.add(probe);
    probe.finally(() => pending.delete(probe));
  }, 20);
  try {
    const started = performance.now();
    const res = await post(base, "/v1/scan", { scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", budget_s: 5, sources: [{ source_id: 1, provider: "workable", entry: { name: "Acme", careers_url: "https://apply.workable.com/acme-example/" } }] });
    const lines = (await res.text()).trim().split("\n").map((l) => JSON.parse(l));
    clearInterval(ticker);
    await Promise.all([...pending]);
    assert.ok(performance.now() - started < 5000, "the scan finishes inside its budget");
    assert.equal(lines.at(-1).type, "summary");
    assert.equal(lines.find((l) => l.type === "source_result").status, "reachable");
    assert.deepEqual(validateLine(lines.find((l) => l.type === "job")), []);
    assert.ok(worst < 1000, `/healthz was delayed ${Math.round(worst)} ms`);
  } finally {
    clearInterval(ticker);
    server.closeAllConnections?.();
    await new Promise((r) => server.close(r));
  }
});

test("contract: 4 hostile avature boards and 1 hostile rss feed in ONE scan keep /healthz fast and end inside the budget", async () => {
  const { BLOCK_SHAPES } = await import("./fixtures/block-shapes.mjs");
  const avature = BLOCK_SHAPES.avature[0].make(1024 * 1024);
  const feeds = [BLOCK_SHAPES.rss[0].make(1024 * 1024), BLOCK_SHAPES.rss[2].make(1024 * 1024)];
  const routes = {};
  const sources = [];
  for (let i = 1; i <= 4; i++) {
    routes[`https://t${i}.avature.net/robots.txt`] = { status: 404 };
    routes[`https://t${i}.avature.net/careers/SearchJobs?jobOffset=0`] = { status: 200, headers: { "content-type": "text/html" }, text: avature };
    sources.push({ source_id: i, provider: "avature", entry: { name: `T${i}`, careers_url: `https://t${i}.avature.net/careers/SearchJobs` }, max_pages: 1 });
  }
  routes["https://www.example.com/robots.txt"] = { status: 404 };
  routes["https://www.example.com/feed/"] = { status: 200, headers: { "content-type": "application/rss+xml" }, text: feeds[0] };
  sources.push({ source_id: 5, provider: "rss", entry: { name: "Feed", rss: { url: "https://www.example.com/feed/" } }, max_pages: 1 });
  routes["https://www.example.net/robots.txt"] = { status: 404 };
  routes["https://www.example.net/feed/"] = { status: 200, headers: { "content-type": "application/rss+xml" }, text: feeds[1] };
  sources.push({ source_id: 6, provider: "rss", entry: { name: "Feed2", rss: { url: "https://www.example.net/feed/" } }, max_pages: 1 });
  const transport = fakeTransport(routes);
  const server = createScanner(Buffer.from(TOKEN), { transport });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  let worst = 0;
  const pending = new Set();
  const ticker = setInterval(() => {
    const t0 = performance.now();
    const probe = fetch(`${base}/healthz`).then(() => { worst = Math.max(worst, performance.now() - t0); }, () => {});
    pending.add(probe);
    probe.finally(() => pending.delete(probe));
  }, 20);
  try {
    const started = performance.now();
    const res = await post(base, "/v1/scan", { scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", budget_s: 5, sources });
    const lines = (await res.text()).trim().split("\n").map((l) => JSON.parse(l));
    clearInterval(ticker);
    await Promise.all([...pending]);
    assert.ok(performance.now() - started < 6500, `scan took ${Math.round(performance.now() - started)} ms against a 5 s budget`);
    assert.equal(lines.at(-1).type, "summary");
    assert.equal(lines.filter((l) => l.type === "source_result").length, 6);
    assert.ok(transport.calls.filter((u) => new URL(u).hostname === "t1.avature.net" && new URL(u).pathname === "/careers/SearchJobs").length > 0, "the hostile board was really fetched");
    assert.equal(transport.calls.filter((u) => u === "https://www.example.com/feed/").length, 1, "the hostile feed was really fetched");
    assert.ok(worst < 1000, `/healthz was delayed ${Math.round(worst)} ms`);
  } finally {
    clearInterval(ticker);
    server.closeAllConnections?.();
    await new Promise((r) => server.close(r));
  }
});
