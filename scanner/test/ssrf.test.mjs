import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { createTransport } from "../lib/transport.mjs";

const PUBLIC = [{ address: "93.184.216.34", family: 4 }];
const resolver = (map) => async (host) => {
  if (!(host in map)) throw Object.assign(new Error("nx"), { code: "ENOTFOUND" });
  return map[host];
};

function strict(map = {}) {
  return createTransport({ lookup: resolver(map), minIntervalMs: 0 });
}

async function refuses(t, url, opts) {
  await assert.rejects(() => t.request(url, opts), (err) => err.code === "SCANNER_BLOCKED_ADDRESS", url);
}

test("ssrf: loopback, rfc1918, link-local literals and numeric spellings are refused before any lookup", async () => {
  const t = strict();
  for (const u of ["https://127.0.0.1/", "https://[::1]/", "https://10.0.0.5/", "https://192.168.1.1/", "https://172.16.4.4/",
    "https://169.254.169.254/latest/meta-data/", "https://2130706433/", "https://0x7f.1/", "https://0177.0.0.1/", "https://[::ffff:127.0.0.1]/",
    "https://[fd00::1]/", "https://[fe80::1]/"]) {
    await refuses(t, u);
  }
  await t.close();
});

test("ssrf: host.docker.internal, localhost, compose service names and internal suffixes are refused", async () => {
  const t = strict({ "host.docker.internal": PUBLIC, api: PUBLIC });
  for (const u of ["https://host.docker.internal/", "https://localhost/", "https://api/", "https://worker:8765/", "https://db.internal/", "https://x.local/"]) {
    await refuses(t, u);
  }
  await t.close();
});

test("ssrf: file, gopher, ftp, data and plain http are refused", async () => {
  const t = strict({ "jobs.example.com": PUBLIC });
  for (const u of ["file:///etc/passwd", "gopher://jobs.example.com/", "ftp://jobs.example.com/", "data:text/plain,hi", "http://jobs.example.com/"]) {
    await refuses(t, u);
  }
  await t.close();
});

test("ssrf: credentials in the URL and non-default ports are refused", async () => {
  const t = strict({ "jobs.example.com": PUBLIC });
  await refuses(t, "https://user:pw@jobs.example.com/");
  await refuses(t, "https://jobs.example.com:22/");
  await refuses(t, "https://jobs.example.com:8080/");
  await t.close();
});

test("ssrf: a name that resolves to a private address is refused at dial time (dns rebinding stub)", async () => {
  let calls = 0;
  const lookup = async () => (calls++ === 0 ? PUBLIC : [{ address: "127.0.0.1", family: 4 }]);
  const t = createTransport({ lookup, minIntervalMs: 0 });
  // The guard validates the answer it will dial every time; a later private answer is refused.
  await assert.rejects(() => t.resolveGuarded("rebind.example.com").then(() => t.resolveGuarded("rebind.example.com")), (e) => e.code === "SCANNER_BLOCKED_ADDRESS");
  await t.close();
});

test("ssrf: a mixed public and private answer set is refused", async () => {
  const t = strict({ "mixed.example.com": [...PUBLIC, { address: "10.0.0.1", family: 4 }] });
  await refuses(t, "https://mixed.example.com/");
  await t.close();
});

test("ssrf: the real socket path uses the guarded lookup (name -> 127.0.0.1 never connects)", async () => {
  let hits = 0;
  const server = createServer((_req, res) => { hits++; res.end("secret"); });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const port = server.address().port;
  const t = strict({ "evil.example.com": [{ address: "127.0.0.1", family: 4 }] });
  // https default port only: the dial must be refused by the lookup guard before any connect.
  await refuses(t, "https://evil.example.com/");
  await t.close();
  await new Promise((r) => server.close(r));
  assert.equal(hits, 0);
  assert.ok(port > 0);
});

test("ssrf: guardedLookup supports both the callback and the all:true calling conventions", async () => {
  const t = strict({ "ok.example.com": PUBLIC, "bad.example.com": [{ address: "169.254.169.254", family: 4 }] });
  await new Promise((resolve, reject) => t.guardedLookup("ok.example.com", {}, (err, addr, fam) => (err ? reject(err) : (assert.equal(addr, "93.184.216.34"), assert.equal(fam, 4), resolve()))));
  await new Promise((resolve, reject) => t.guardedLookup("ok.example.com", { all: true }, (err, list) => (err ? reject(err) : (assert.deepEqual(list, PUBLIC), resolve()))));
  await new Promise((resolve) => t.guardedLookup("bad.example.com", { all: true }, (err) => { assert.equal(err.code, "SCANNER_BLOCKED_ADDRESS"); resolve(); }));
  await t.close();
});

// Redirect handling uses the test-only loopback switch so a real local server can answer.
function localTransport() {
  return createTransport({ minIntervalMs: 0, unsafeForTests: { allowLoopback: true, allowHttp: true } });
}

test("redirects: redirect:'error' refuses any 3xx, 'manual' returns it", async () => {
  const server = createServer((_req, res) => { res.writeHead(302, { location: "http://127.0.0.1:1/x" }); res.end(); });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${server.address().port}/`;
  const t = localTransport();
  await assert.rejects(() => t.request(base), (e) => e.code === "redirect_refused");
  const manual = await t.request(base, { redirect: "manual" });
  assert.equal(manual.status, 302);
  await t.close();
  await new Promise((r) => server.close(r));
});

test("redirects: there is no follow mode, any value but error/manual is refused", async () => {
  const t = localTransport();
  for (const redirect of ["follow", "FOLLOW", true, 1, "x"]) {
    await assert.rejects(() => t.request("http://127.0.0.1:9/", { redirect }), TypeError, String(redirect));
  }
  await t.close();
});

test("redirects: the hop-by-hop walker re-validates every hop and stops at the hop limit", async () => {
  const { getFollowingRobots } = await import("../lib/follow.mjs");
  const allow = async () => ({ allowed: true, code: "robots_allowed", reason: "" });
  const hop = (location) => ({ status: 302, headers: new Headers({ location }), text: "", bytes: 0 });
  const t = strict({ "jobs.example.com": PUBLIC });
  for (const location of ["http://127.0.0.1/admin", "https://169.254.169.254/", "https://localhost/", "https://[::1]/", "https://api/", "file:///etc/passwd", "http://jobs.example.com/x"]) {
    const fake = { checkUrl: t.checkUrl, exchange: async () => hop(location) };
    await assert.rejects(() => getFollowingRobots(fake, allow, "https://jobs.example.com/a"), (e) => e.code === "SCANNER_BLOCKED_ADDRESS", location);
  }
  let calls = 0;
  const loop = { checkUrl: t.checkUrl, exchange: async () => { calls++; return hop(`/n${calls}`); } };
  await assert.rejects(() => getFollowingRobots(loop, allow, "https://jobs.example.com/a"), (e) => e.code === "too_many_redirects");
  assert.equal(calls, 6);
  await t.close();
});
