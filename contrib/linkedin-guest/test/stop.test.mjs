import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { run, EXIT, LIMITS } from "../src/run.js";
import { assertAllowedUrl, guardedGet, WallError, USER_AGENT } from "../src/guarded-fetch.js";
import { appBase } from "../src/ingest.js";
import { fakes, FakeResponse, fixture } from "./helpers.mjs";

const TOKEN = "jhp_it_" + "B".repeat(43);
const NOW = 1_800_000_000_000;

function options(overrides = {}) {
  return { queries: ["ml engineer"], location: "Example City", accepted: true, token: TOKEN, appBase: "http://127.0.0.1:8765",
    statePath: join(mkdtempSync(join(tmpdir(), "jhp-guest-")), "state.json"), ...overrides };
}

const linkedinOk = (url) => new FakeResponse(200, url.includes("/seeMoreJobPostings/") ? fixture("search.html") : fixture("detail.html"));
const exec = (opts, f) => run(opts, { fetchFn: f.fetchFn, appFetch: f.appFetch, pacer: f.pacer, now: () => NOW });

test("off_by_default: without the explicit flag nothing is requested", async () => {
  const f = fakes({ linkedin: linkedinOk });
  const result = await exec(options({ accepted: false }), f);
  assert.equal(result.exit, EXIT.REFUSED);
  assert.equal(f.calls.linkedin.length + f.calls.app.length, 0);
  assert.match(result.message, /Off by default/);
});

test("a missing token or missing query is refused before any request", async () => {
  for (const o of [{ token: "" }, { queries: [] }, { location: "" }, { queries: Array(LIMITS.maxQueries + 1).fill("q") }]) {
    const f = fakes({ linkedin: linkedinOk });
    assert.equal((await exec(options(o), f)).exit, EXIT.REFUSED);
    assert.equal(f.calls.linkedin.length, 0);
  }
});

test("stops_on_first_429: one search, one 429 on the first detail, then nothing more, and the wall is reported", async () => {
  const f = fakes({ linkedin: (url) => (url.includes("/seeMoreJobPostings/") ? new FakeResponse(200, fixture("search.html")) : new FakeResponse(429)) });
  const result = await exec(options(), f);
  assert.equal(result.exit, EXIT.WALL);
  assert.equal(result.wall, "rate_limited");
  assert.equal(f.calls.linkedin.length, 2, "no retry, no third request");
  const events = f.calls.app.filter((c) => c.url.endsWith("/events"));
  assert.equal(events.length, 1);
  assert.equal(events[0].body.wall, "rate_limited");
});

test("no_retry_on_authwall: a redirect to the auth wall ends the run after exactly one request", async () => {
  const f = fakes({ linkedin: () => new FakeResponse(302, "", { location: "https://www.linkedin.com/authwall?trk=x" }) });
  const result = await exec(options(), f);
  assert.equal(result.wall, "login");
  assert.equal(f.calls.linkedin.length, 1);
  assert.equal(f.calls.linkedin[0].init.redirect, "manual");
});

for (const [name, response, wall] of [
  ["999", new FakeResponse(999), "blocked"],
  ["403", new FakeResponse(403), "blocked"],
  ["401", new FakeResponse(401), "login"],
  ["a CAPTCHA page", new FakeResponse(200, "<html><div class='g-recaptcha'></div></html>"), "captcha"],
  ["a human check", new FakeResponse(200, "<title>Just a moment...</title>"), "human_check"],
  ["an auth wall page", new FakeResponse(200, "<a href='/authwall'>Sign in</a>"), "login"],
]) {
  test(`${name} stops the run at once, no retry`, async () => {
    const f = fakes({ linkedin: () => response });
    const result = await exec(options(), f);
    assert.equal(result.exit, EXIT.WALL);
    assert.equal(result.wall, wall);
    assert.equal(f.calls.linkedin.length, 1);
  });
}

test("a 5xx gets exactly one retry, then the run ends", async () => {
  const f = fakes({ linkedin: () => new FakeResponse(503) });
  const result = await exec(options(), f);
  assert.equal(result.exit, EXIT.WALL);
  assert.equal(f.calls.linkedin.length, 2);
});

test("a 5xx followed by success continues", async () => {
  const f = fakes({ linkedin: (url, n) => (n === 1 ? new FakeResponse(500) : linkedinOk(url)) });
  const result = await exec(options(), f);
  assert.equal(result.exit, EXIT.OK);
});

test("happy path posts one contrib body per open posting, with the contrib shape and no cookies", async () => {
  const f = fakes({ linkedin: linkedinOk });
  const result = await exec(options({ queries: ["ml engineer"] }), f);
  assert.equal(result.exit, EXIT.OK);
  assert.ok(result.posted >= 1);
  const post = f.calls.app.find((c) => c.url.endsWith("/postings") && Object.keys(c.body).length > 0);
  assert.equal(post.url, "http://127.0.0.1:8765/api/ingest/v1/postings");
  assert.equal(post.init.headers.Authorization, `Bearer ${TOKEN}`);
  assert.equal(post.init.headers.Origin, undefined, "contrib tokens must not send an Origin");
  assert.equal(post.body.capture.method, "guest_cli");
  assert.equal(post.body.source, "linkedin");
  assert.ok(!/<[a-z/]/i.test(post.body.description_text));
  for (const call of f.calls.linkedin) {
    assert.equal(call.init.headers.Cookie, undefined);
    assert.equal(call.init.headers.Authorization, undefined);
    assert.equal(call.init.headers["User-Agent"], USER_AGENT);
    assert.equal(call.init.credentials, "omit");
  }
});

test("limits: 3 pages per query, 20 details per run", async () => {
  const cards = (start) => Array.from({ length: 10 }, (_, i) => `<li data-entity-urn="urn:li:jobPosting:${4200000000 + start + i}"><h3 class="base-search-card__title">Role ${start + i}</h3></li>`).join("");
  let page = 0;
  const f = fakes({ linkedin: (url) => (url.includes("/seeMoreJobPostings/") ? new FakeResponse(200, cards((page++) * 10)) : new FakeResponse(404)) });
  const result = await exec(options({ queries: ["a", "b", "c"] }), f);
  const searches = f.calls.linkedin.filter((c) => c.url.includes("/seeMoreJobPostings/")).length;
  const details = f.calls.linkedin.length - searches;
  assert.equal(details, LIMITS.maxDetailsPerRun);
  assert.ok(searches <= LIMITS.maxQueries * LIMITS.maxPagesPerQuery);
  assert.equal(result.exit, EXIT.OK);
});

test("2 runs per 24 hours; the third is refused without any request", async () => {
  const opts = options();
  for (let i = 0; i < 2; i++) assert.equal((await exec(opts, fakes({ linkedin: linkedinOk }))).exit, EXIT.OK);
  const f = fakes({ linkedin: linkedinOk });
  const third = await exec(opts, f);
  assert.equal(third.exit, EXIT.REFUSED);
  assert.equal(f.calls.linkedin.length, 0);
  const later = await run(opts, { fetchFn: f.fetchFn, appFetch: f.appFetch, pacer: f.pacer, now: () => NOW + 25 * 3600 * 1000 });
  assert.equal(later.exit, EXIT.OK);
});

test("a wall is recorded; three walls in 24 hours pause the source until the state file is deleted", async () => {
  const opts = options();
  await exec(opts, fakes({ linkedin: () => new FakeResponse(429) }));
  assert.equal(JSON.parse(readFileSync(opts.statePath, "utf8")).walls.length, 1);
  writeFileSync(opts.statePath, JSON.stringify({ runs: [], walls: [NOW - 1000, NOW - 2000, NOW - 3000] }));
  const f = fakes({ linkedin: linkedinOk });
  const blocked = await exec(opts, f);
  assert.equal(blocked.exit, EXIT.REFUSED);
  assert.match(blocked.message, /paused/);
  assert.equal(f.calls.linkedin.length, 0);
  writeFileSync(opts.statePath, JSON.stringify({ runs: [], walls: [NOW - 25 * 3600 * 1000] }));
  assert.equal((await exec(opts, fakes({ linkedin: linkedinOk }))).exit, EXIT.OK);
});

test("the pause is sticky: the third wall sets paused, which survives 24 hours and only deleting the file clears it", async () => {
  const opts = options();
  writeFileSync(opts.statePath, JSON.stringify({ runs: [], walls: [NOW - 2000, NOW - 1000] }));
  const third = await exec(opts, fakes({ linkedin: () => new FakeResponse(403) }));
  assert.equal(third.exit, EXIT.WALL);
  assert.equal(JSON.parse(readFileSync(opts.statePath, "utf8")).paused, true);
  for (const later of [3 * 3600 * 1000, 25 * 3600 * 1000, 30 * 24 * 3600 * 1000]) {
    const f = fakes({ linkedin: linkedinOk });
    const result = await run(opts, { fetchFn: f.fetchFn, appFetch: f.appFetch, pacer: f.pacer, now: () => NOW + later });
    assert.equal(result.exit, EXIT.REFUSED, `+${later} ms`);
    assert.match(result.message, /until you delete the state file/);
    assert.equal(f.calls.linkedin.length, 0);
  }
  rmSync(opts.statePath);
  assert.equal((await exec(opts, fakes({ linkedin: linkedinOk }))).exit, EXIT.OK);
});

test("a corrupt or wrong-typed state file refuses to run instead of resetting the limits", async () => {
  for (const content of ["not json", "[]", "null", '{"runs":"x","walls":[]}', '{"runs":[],"walls":[1,"a"]}', '{"runs":[],"walls":[],"paused":"yes"}', ""]) {
    const opts = options();
    writeFileSync(opts.statePath, content);
    const f = fakes({ linkedin: linkedinOk });
    const result = await exec(opts, f);
    assert.equal(result.exit, EXIT.REFUSED, content);
    assert.match(result.message, /state file/);
    assert.equal(f.calls.linkedin.length, 0);
    assert.equal(readFileSync(opts.statePath, "utf8"), content, "the file is left untouched");
  }
});

test("the app is checked BEFORE the first LinkedIn request: a refused token means zero LinkedIn requests and no run is recorded", async () => {
  for (const status of [401, 403, 429]) {
    const opts = options();
    const f = fakes({ linkedin: linkedinOk, app: () => new FakeResponse(status) });
    const result = await exec(opts, f);
    assert.equal(result.exit, EXIT.ERROR, String(status));
    assert.equal(f.calls.linkedin.length, 0);
    assert.equal(f.calls.app.length, 1);
    assert.match(result.message, /nothing was requested from LinkedIn/);
    assert.equal(existsSync(opts.statePath), false, "a refused start does not use up a run");
  }
});

test("an unreachable app means zero LinkedIn requests", async () => {
  const f = fakes({ linkedin: linkedinOk });
  const result = await run(options(), { fetchFn: f.fetchFn, appFetch: async () => { throw new TypeError("fetch failed"); }, pacer: f.pacer, now: () => NOW });
  assert.equal(result.exit, EXIT.ERROR);
  assert.match(result.message, /not reachable/);
  assert.equal(f.calls.linkedin.length, 0);
});

test("the app disappearing mid-run ends the run cleanly instead of crashing", async () => {
  const f = fakes({ linkedin: linkedinOk });
  let calls = 0;
  const appFetch = async (url, init) => {
    calls += 1;
    if (calls > 1) throw new TypeError("fetch failed");
    return f.appFetch(url, init);
  };
  const result = await run(options(), { fetchFn: f.fetchFn, appFetch, pacer: f.pacer, now: () => NOW });
  assert.equal(result.exit, EXIT.ERROR);
  assert.match(result.message, /stopped answering/);
});

test("the app refusing the token mid-run stops the run (no hammering)", async () => {
  const f = fakes({ linkedin: linkedinOk, app: (_u, n, body) => new FakeResponse(Object.keys(body).length === 0 ? 422 : 401) });
  const result = await exec(options(), f);
  assert.equal(result.exit, EXIT.ERROR);
  assert.equal(f.calls.app.length, 2);
});

test("SSRF: only LinkedIn's jobs-guest API is ever requested", async () => {
  for (const bad of ["https://evil.example.net/jobs-guest/jobs/api/x", "http://www.linkedin.com/jobs-guest/jobs/api/x",
    "https://www.linkedin.com.evil.example/jobs-guest/jobs/api/x", "https://www.linkedin.com@evil.example/jobs-guest/jobs/api/x",
    "https://www.linkedin.com/feed/", "https://127.0.0.1/jobs-guest/jobs/api/", "file:///etc/passwd", "not a url"]) {
    assert.throws(() => assertAllowedUrl(bad), undefined, bad);
  }
  assertAllowedUrl("https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4100000001");
  const f = fakes();
  await assert.rejects(() => guardedGet("https://evil.example.net/x", { fetchFn: f.fetchFn, pacer: f.pacer }));
  assert.equal(f.calls.linkedin.length, 0);
});

test("the app address must be loopback http", () => {
  assert.equal(appBase("http://127.0.0.1:8765"), "http://127.0.0.1:8765");
  for (const bad of ["https://127.0.0.1:8765", "http://evil.example.net", "http://192.168.0.2:8765", "http://user:pw@127.0.0.1:8765"]) {
    assert.throws(() => appBase(bad), undefined, bad);
  }
});

test("oversized responses end the run", async () => {
  const f = fakes({ linkedin: () => new FakeResponse(200, "x".repeat(2 * 1024 * 1024 + 10)) });
  const result = await exec(options(), f);
  assert.equal(result.exit, EXIT.WALL);
  assert.ok(new WallError("blocked", "x") instanceof Error);
});

test("the body is streamed and the download is cancelled once it passes the 2 MB cap", async () => {
  let pulled = 0;
  let cancelled = false;
  const endless = new FakeResponse(200, "");
  Object.defineProperty(endless, "body", {
    get: () => new ReadableStream({
      pull(controller) {
        pulled += 1;
        controller.enqueue(new Uint8Array(65536));
      },
      cancel() {
        cancelled = true;
      },
    }),
  });
  const f = fakes({ linkedin: () => endless });
  const result = await exec(options(), f);
  assert.equal(result.exit, EXIT.WALL);
  assert.equal(cancelled, true);
  assert.ok(pulled <= 40, `pulled ${pulled} chunks`);
});

test("a declared Content-Length over the cap ends the run before reading", async () => {
  const f = fakes({ linkedin: () => new FakeResponse(200, "x", { "content-length": String(3 * 1024 * 1024) }) });
  assert.equal((await exec(options(), f)).exit, EXIT.WALL);
});

test("the request URL is the normalised one: dot segments cannot leave the jobs-guest API", () => {
  assert.throws(() => assertAllowedUrl("https://www.linkedin.com/jobs-guest/jobs/api/../../../feed/"));
  assert.throws(() => assertAllowedUrl("https://WWW.LINKEDIN.COM:443@evil.example/jobs-guest/jobs/api/x"));
  assert.equal(assertAllowedUrl("https://WWW.LinkedIn.com/jobs-guest/jobs/api/jobPosting/1"), "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/1");
});
