import { test } from "node:test";
import assert from "node:assert/strict";
import { makeRobotsGate, robotsState, robotsAllows, BoundedPolicyCache } from "../lib/robots.mjs";
import { scope } from "../lib/scope.mjs";

/** Fake transport context: `routes` maps a URL to {status, text, headers}. Unknown URLs throw like a network error. */
function fakeCtx(routes, calls = []) {
  return {
    async fetchRaw(url) {
      calls.push(url);
      const r = routes[url];
      if (r instanceof Error) throw r;
      if (!r) throw Object.assign(new Error("no route"), { code: "ENOTFOUND" });
      return { status: r.status, headers: new Headers(r.headers ?? {}), text: r.text ?? "", bytes: 0 };
    },
  };
}
const ROBOTS = "https://jobs.example.com/robots.txt";
const gateFor = (r, calls) => makeRobotsGate(fakeCtx({ [ROBOTS]: r }, calls));

test("robots: longest match wins and an Allow can carve out of a Disallow", async () => {
  const gate = gateFor({ status: 200, text: "User-agent: *\nDisallow: /careers\nAllow: /careers/open\n" });
  assert.equal((await gate("https://jobs.example.com/careers/open/1")).allowed, true);
  assert.equal((await gate("https://jobs.example.com/careers/closed")).allowed, false);
});

test("robots: an equal-length Allow and Disallow tie goes to Disallow", async () => {
  const gate = gateFor({ status: 200, text: "User-agent: *\nAllow: /jobs\nDisallow: /jobs\n" });
  const v = await gate("https://jobs.example.com/jobs");
  assert.equal(v.allowed, false);
  assert.equal(robotsState(v), "disallowed");
});

test("robots: the scanner's own group beats the * group", async () => {
  const gate = gateFor({ status: 200, text: "User-agent: *\nDisallow: /\n\nUser-agent: JobHuntPipeline-Scanner\nDisallow: /private\n" });
  assert.equal((await gate("https://jobs.example.com/jobs")).allowed, true);
  assert.equal((await gate("https://jobs.example.com/private/x")).allowed, false);
});

test("robots: wildcard and end anchors; a pathological pattern cannot hang the matcher", async () => {
  const gate = gateFor({ status: 200, text: `User-agent: *\nDisallow: /*.json$\nDisallow: /${"*a".repeat(60)}*b$\n` });
  assert.equal((await gate("https://jobs.example.com/x/list.json")).allowed, false);
  assert.equal((await gate("https://jobs.example.com/x/list.json.html")).allowed, true);
  const started = Date.now();
  assert.equal((await gate(`https://jobs.example.com/${"a".repeat(2000)}`)).allowed, true);
  assert.ok(Date.now() - started < 1500);
});

test("robots: a leading UTF-8 BOM does not hide the first directive", async () => {
  const gate = gateFor({ status: 200, text: "﻿User-agent: *\nDisallow: /jobs\n" });
  assert.equal((await gate("https://jobs.example.com/jobs/1")).allowed, false);
});

test("robots: 404 and 410 mean no policy (allowed); other 4xx and 5xx fail closed", async () => {
  for (const status of [404, 410]) {
    const v = await gateFor({ status })("https://jobs.example.com/jobs");
    assert.equal(v.allowed, true, String(status));
  }
  for (const status of [401, 403, 429, 500, 503]) {
    const v = await gateFor({ status })("https://jobs.example.com/jobs");
    assert.equal(v.allowed, false, String(status));
    assert.equal(robotsState(v), "unreadable");
  }
});

test("robots: a 200 HTML error page is not a robots.txt and is denied", async () => {
  const v = await gateFor({ status: 200, text: "<html><body>Oops</body></html>" })("https://jobs.example.com/jobs");
  assert.equal(v.allowed, false);
  assert.equal(v.code, "robots_not_robots_txt");
});

test("robots: an empty 200 is allow-all", async () => {
  assert.equal((await gateFor({ status: 200, text: "" })("https://jobs.example.com/jobs")).allowed, true);
});

test("robots: network failure and oversize bodies deny", async () => {
  const down = makeRobotsGate(fakeCtx({ [ROBOTS]: Object.assign(new Error("x"), { code: "ECONNRESET" }) }));
  assert.equal((await down("https://jobs.example.com/a")).allowed, false);
  const big = makeRobotsGate(fakeCtx({ [ROBOTS]: Object.assign(new Error("big"), { code: "response_too_large" }) }));
  assert.equal((await big("https://jobs.example.com/a")).code, "robots_too_large");
  const blocked = makeRobotsGate(fakeCtx({ [ROBOTS]: Object.assign(new Error("b"), { code: "SCANNER_BLOCKED_ADDRESS" }) }));
  assert.equal((await blocked("https://jobs.example.com/a")).code, "robots_blocked_address");
});

test("robots: redirects are followed by hand and capped", async () => {
  const calls = [];
  const gate = makeRobotsGate(fakeCtx({
    [ROBOTS]: { status: 301, headers: { location: "https://www.example.com/robots.txt" } },
    "https://www.example.com/robots.txt": { status: 200, text: "User-agent: *\nDisallow: /jobs\n" },
  }, calls));
  assert.equal((await gate("https://jobs.example.com/jobs")).allowed, false);
  const loop = makeRobotsGate(fakeCtx({ [ROBOTS]: { status: 302, headers: { location: ROBOTS } } }));
  assert.equal((await loop("https://jobs.example.com/jobs")).code, "robots_too_many_redirects");
  const toPrivate = makeRobotsGate(fakeCtx({ [ROBOTS]: { status: 302, headers: { location: "https://127.0.0.1/robots.txt" } } }));
  assert.equal((await toPrivate("https://jobs.example.com/jobs")).code, "robots_blocked_address");
});

test("robots: the policy is fetched once per origin and the cache is bounded", async () => {
  const calls = [];
  const cache = new BoundedPolicyCache({ max: 2 });
  const gate = makeRobotsGate(fakeCtx({ [ROBOTS]: { status: 200, text: "User-agent: *\nDisallow:\n" } }, calls), { cache });
  await gate("https://jobs.example.com/a");
  await gate("https://jobs.example.com/b");
  assert.equal(calls.length, 1);
  cache.set("o1", 1); cache.set("o2", 2); cache.set("o3", 3);
  assert.equal(cache.entries.size, 2);
});

test("robots: with no gate in scope the provider-facing gate denies", async () => {
  assert.equal((await robotsAllows("https://jobs.example.com/a")).allowed, false);
  const v = await scope.run({ robots: async () => ({ allowed: true, code: "x", reason: "y" }) }, () => robotsAllows("https://jobs.example.com/a"));
  assert.equal(v.allowed, true);
});

test("robots: only http(s) URLs are checked", async () => {
  const v = await gateFor({ status: 200, text: "" })("file:///etc/passwd");
  assert.equal(v.allowed, false);
});

test("robots: hosts are not pre-resolved (the transport's dial-time guard is the only address check) unless a resolver is injected", async () => {
  const gate = gateFor({ status: 200, text: "User-agent: *\nDisallow:\n" });
  assert.equal((await gate("https://jobs.example.com/a")).allowed, true);
  const { robotsAllows: vendored } = await import("../vendor/lib/robots-check.mjs");
  const fetchImpl = async () => ({ status: 200, headers: new Headers(), text: async () => "" });
  const seen = [];
  const blocked = await vendored("https://jobs.example.com/a", { fetchImpl, cache: new Map(), resolver: async (h) => { seen.push(h); return ["10.0.0.1"]; } });
  assert.equal(blocked.code, "robots_blocked_address");
  assert.deepEqual(seen, ["jobs.example.com"]);
});
