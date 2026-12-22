import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { gzipSync, brotliCompressSync } from "node:zlib";
import { createTransport, makeHostPacer, contentTypeAllowed, resolveMaxBytes, HARD_MAX_BODY_BYTES } from "../lib/transport.mjs";

async function withServer(handler, fn) {
  const server = createServer(handler);
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const t = createTransport({ minIntervalMs: 0, unsafeForTests: { allowLoopback: true, allowHttp: true } });
  try {
    await fn(t, `http://127.0.0.1:${server.address().port}`);
  } finally {
    await t.close();
    server.closeAllConnections?.();
    await new Promise((r) => server.close(r));
  }
}

test("caps: a 50 MB response is aborted at the cap, not buffered", async () => {
  let sent = 0;
  await withServer((_req, res) => {
    res.writeHead(200, { "content-type": "application/json" });
    const chunk = Buffer.alloc(64 * 1024, 97);
    const pump = () => {
      while (sent < 50 * 1024 * 1024) {
        sent += chunk.length;
        if (!res.write(chunk)) { res.once("drain", pump); return; }
      }
      res.end();
    };
    pump();
  }, async (t, base) => {
    await assert.rejects(() => t.request(`${base}/big`, { maxBytes: 1024 * 1024 }), (e) => e.code === "response_too_large");
    assert.ok(sent < 20 * 1024 * 1024, `server sent ${sent} bytes before the abort`);
  });
});

test("caps: a declared content-length over the cap is refused before reading", async () => {
  await withServer((_req, res) => {
    res.writeHead(200, { "content-type": "text/html", "content-length": String(5 * 1024 * 1024) });
    res.write("x");
    setTimeout(() => res.destroy(), 200);
  }, async (t, base) => {
    await assert.rejects(() => t.request(`${base}/`, { maxBytes: 1024 }), (e) => e.code === "response_too_large");
  });
});

test("caps: a gzip bomb is aborted on the decoded stream", async () => {
  const bomb = gzipSync(Buffer.alloc(200 * 1024 * 1024, 48), { level: 9 });
  assert.ok(bomb.length < 1024 * 1024, "the bomb itself is small on the wire");
  await withServer((_req, res) => {
    res.writeHead(200, { "content-type": "application/json", "content-encoding": "gzip" });
    res.end(bomb);
  }, async (t, base) => {
    await assert.rejects(() => t.request(`${base}/bomb`, { maxBytes: 2 * 1024 * 1024 }), (e) => e.code === "response_too_large");
  });
});

test("caps: a brotli bomb is aborted on the decoded stream", async () => {
  const bomb = brotliCompressSync(Buffer.alloc(30 * 1024 * 1024, 48));
  await withServer((_req, res) => {
    res.writeHead(200, { "content-type": "text/html", "content-encoding": "br" });
    res.end(bomb);
  }, async (t, base) => {
    await assert.rejects(() => t.request(`${base}/bomb`, { maxBytes: 1024 * 1024 }), (e) => e.code === "response_too_large");
  });
});

test("caps: maxBytes is clamped to the hard ceiling and rejects nonsense", () => {
  assert.equal(resolveMaxBytes(undefined), 2 * 1024 * 1024);
  assert.equal(resolveMaxBytes(10 ** 12), HARD_MAX_BODY_BYTES);
  for (const bad of [0, -1, NaN, "x", 0.5]) assert.throws(() => resolveMaxBytes(bad), TypeError);
});

test("content-type allowlist: json, xml, html, text pass; binary does not", async () => {
  for (const ok of ["application/json", "application/json; charset=utf-8", "application/ld+json", "text/html", "text/plain", "application/xml", "application/rss+xml", "application/atom+xml", "text/xml", "application/xhtml+xml", undefined]) {
    assert.equal(contentTypeAllowed(ok), true, String(ok));
  }
  for (const bad of ["application/pdf", "application/octet-stream", "image/png", "application/zip", "video/mp4", "application/x-msdownload"]) {
    assert.equal(contentTypeAllowed(bad), false, bad);
  }
  await withServer((_req, res) => { res.writeHead(200, { "content-type": "application/pdf" }); res.end("%PDF-1.4"); }, async (t, base) => {
    await assert.rejects(() => t.request(`${base}/x`), (e) => e.code === "unsupported_content_type");
  });
});

test("timeouts: a stalled response is aborted and tagged timedOut", async () => {
  await withServer((_req, res) => { res.writeHead(200, { "content-type": "text/plain" }); res.write("a"); }, async (t, base) => {
    await assert.rejects(() => t.request(`${base}/slow`, { timeoutMs: 150 }), (e) => e.timedOut === true);
  });
});

test("scope: an aborted scope signal stops an in-flight request", async () => {
  await withServer((_req, res) => { res.writeHead(200, { "content-type": "text/plain" }); res.write("a"); }, async (t, base) => {
    const ac = new AbortController();
    setTimeout(() => ac.abort(), 100);
    await assert.rejects(() => t.withScope({ signal: ac.signal }, () => t.request(`${base}/slow`, { timeoutMs: 5000 })));
  });
});

test("errors: non-2xx carries status, capped body and retry-after", async () => {
  await withServer((_req, res) => { res.writeHead(429, { "retry-after": "7", "content-type": "text/plain" }); res.end("slow down"); }, async (t, base) => {
    await assert.rejects(() => t.request(`${base}/`), (e) => e.status === 429 && e.retryAfter === "7" && e.body === "slow down");
  });
});

test("net hits: host only, status and decoded byte count, errors reported too", async () => {
  await withServer((req, res) => {
    if (req.url.startsWith("/ok")) { res.writeHead(200, { "content-type": "text/plain" }); res.end("héllo"); } else { res.writeHead(503); res.end("no"); }
  }, async (t, base) => {
    const hits = [];
    await t.withScope({ onHit: (h) => hits.push(h) }, async () => {
      await t.request(`${base}/ok?secret=1`);
      await t.request(`${base}/down`).catch(() => {});
    });
    assert.equal(hits.length, 2);
    assert.deepEqual(Object.keys(hits[0]).sort(), ["bytes", "host", "status"]);
    assert.equal(hits[0].host, "127.0.0.1");
    assert.equal(hits[0].status, "200");
    assert.equal(hits[0].bytes, Buffer.byteLength("héllo"));
    assert.equal(hits[1].status, "503");
  });
});

test("pacing: one request at a time per host, spaced by the minimum interval", async () => {
  let clock = 0;
  const waits = [];
  const pace = makeHostPacer({ minMs: 1000, now: () => clock, sleep: async (ms) => { waits.push(ms); clock += ms; } });
  const order = [];
  const run = (host, id) => pace(host, async () => { order.push(`start:${id}`); await Promise.resolve(); order.push(`end:${id}`); });
  await Promise.all([run("a.example.com", 1), run("a.example.com", 2), run("b.example.com", 3)]);
  assert.deepEqual(order.filter((x) => x.endsWith(":1") || x.endsWith(":2")), ["start:1", "end:1", "start:2", "end:2"]);
  assert.equal(waits.length, 1);
  assert.ok(waits[0] > 0 && waits[0] <= 1000);
});

import { paceKeyFor } from "../lib/transport.mjs";

test("pacing: tenants of one multi-tenant platform share a key; other hosts keep their own", () => {
  assert.equal(paceKeyFor("acme.teamtailor.com"), "teamtailor.com");
  assert.equal(paceKeyFor("other.TeamTailor.com."), "teamtailor.com");
  assert.equal(paceKeyFor("acme.wd3.myworkdayjobs.com"), "myworkdayjobs.com");
  assert.equal(paceKeyFor("acme.fa.us2.oraclecloud.com"), "oraclecloud.com");
  assert.equal(paceKeyFor("boards-api.greenhouse.io"), "greenhouse.io");
  assert.equal(paceKeyFor("job-boards.eu.greenhouse.io"), "greenhouse.io");
  assert.equal(paceKeyFor("api.lever.co"), "lever.co");
  assert.equal(paceKeyFor("jobs.example.com"), "jobs.example.com");
  assert.equal(paceKeyFor("evilgreenhouse.io"), "evilgreenhouse.io", "a suffix match is on a label boundary");
  assert.equal(paceKeyFor("greenhouse.io.evil.example"), "greenhouse.io.evil.example");
});

test("pacing: the transport paces every request under the platform key", async () => {
  const keys = [];
  const pacer = async (key, fn) => { keys.push(key); return fn(); };
  await withServer((_req, res) => { res.writeHead(200, { "content-type": "text/plain" }); res.end("ok"); }, async (_t, base) => {
    const t = createTransport({ pacer, unsafeForTests: { allowLoopback: true, allowHttp: true } });
    await t.request(`${base}/a`);
    await t.close();
  });
  assert.deepEqual(keys, ["127.0.0.1"]);
});
