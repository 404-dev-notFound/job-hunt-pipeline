import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { EventEmitter } from "node:events";
import { createScanner, lineWriter, loadToken, tokenMatches } from "../service.mjs";

const TOKEN = "a".repeat(64);

async function withServer(fn) {
  const server = createScanner(Buffer.from(TOKEN));
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    await fn(base);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test("healthz answers without a token", async () => {
  await withServer(async (base) => {
    const res = await fetch(`${base}/healthz`);
    assert.equal(res.status, 200);
    assert.equal((await res.json()).status, "ok");
  });
});

test("v1 routes require the scanner token", async () => {
  await withServer(async (base) => {
    assert.equal((await fetch(`${base}/v1/scan`, { method: "POST" })).status, 401);
    const wrong = await fetch(`${base}/v1/scan`, { method: "POST", headers: { "x-scanner-token": "b".repeat(64) } });
    assert.equal(wrong.status, 401);
    const right = await fetch(`${base}/v1/scan`, { method: "POST", headers: { "x-scanner-token": TOKEN } });
    assert.equal(right.status, 415, "authenticated but no JSON body");
  });
});

test("unknown paths are 404", async () => {
  await withServer(async (base) => {
    assert.equal((await fetch(`${base}/admin`)).status, 404);
  });
});

test("token comparison rejects other lengths and types", () => {
  const expected = Buffer.from(TOKEN);
  assert.equal(tokenMatches(expected, TOKEN), true);
  assert.equal(tokenMatches(expected, TOKEN.slice(1)), false);
  assert.equal(tokenMatches(expected, undefined), false);
  assert.equal(tokenMatches(expected, ["x"]), false);
});

test("token file must be 64 hex chars", () => {
  const dir = mkdtempSync(join(tmpdir(), "scanner-test-"));
  const good = join(dir, "good");
  const bad = join(dir, "bad");
  writeFileSync(good, `${TOKEN}\n`);
  writeFileSync(bad, "short");
  assert.equal(loadToken(good).toString(), TOKEN);
  assert.throws(() => loadToken(bad), /malformed/);
});

import { request as httpRequest } from "node:http";

function rawPost(base, path, { chunks, delayMs = 0, headers = {} }) {
  return new Promise((resolve) => {
    const url = new URL(base);
    const req = httpRequest({ hostname: url.hostname, port: url.port, path, method: "POST", headers: { "x-scanner-token": TOKEN, "content-type": "application/json", ...headers } }, (res) => {
      res.resume();
      res.on("end", () => resolve(res.statusCode));
    });
    req.on("error", () => resolve("closed"));
    (async () => {
      for (const c of chunks) {
        if (req.destroyed) return;
        req.write(c);
        if (delayMs) await new Promise((r) => setTimeout(r, delayMs));
      }
      req.end();
    })();
  });
}

test("body: a chunked body over the cap is refused with 413 (no content-length to check)", async () => {
  await withServer(async (base) => {
    const status = await rawPost(base, "/v1/fetch-posting", { chunks: ["{\"url\":\"", "x".repeat(20 * 1024), "\"}"] });
    assert.equal(status, 413);
  });
});

test("body: a stalled body is cut at the deadline and frees its slot (4 slow clients cannot make the service busy)", async () => {
  const server = createScanner(Buffer.from(TOKEN), { bodyDeadlineMs: 150 });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    const slow = Array.from({ length: 6 }, () => rawPost(base, "/v1/liveness", { chunks: ["{", " ", " ", " ", " ", " ", "\"items\":[]}"], delayMs: 100 }));
    await new Promise((r) => setTimeout(r, 60));
    const probe = await fetch(`${base}/v1/liveness`, { method: "POST", headers: { "x-scanner-token": TOKEN, "content-type": "application/json" }, body: JSON.stringify({ items: [] }) });
    assert.equal(probe.status, 503, "while 4 slow bodies hold the slots the service is busy");
    const results = await Promise.all(slow);
    assert.ok(results.every((r) => r === 408 || r === 503), JSON.stringify(results));
    assert.ok(results.includes(408), "slow bodies are cut with 408");
    const after = await fetch(`${base}/v1/liveness`, { method: "POST", headers: { "x-scanner-token": TOKEN, "content-type": "application/json" }, body: JSON.stringify({ items: [] }) });
    assert.equal(after.status, 200, "slots are free again");
  } finally {
    server.closeAllConnections?.();
    await new Promise((r) => server.close(r));
  }
});

test("lines written while the client is behind share one pair of listeners and all resume", async () => {
  const res = Object.assign(new EventEmitter(), { full: true, destroyed: false, written: [], write(line) { this.written.push(line); return !this.full; } });
  const emit = lineWriter(res);
  for (let round = 0; round < 3; round++) {
    const waits = Array.from({ length: 50 }, (_, i) => emit(`${i}\n`));
    assert.ok(waits.every((w) => w instanceof Promise));
    assert.deepEqual([res.listenerCount("drain"), res.listenerCount("close")], [1, 1]);
    res.emit(round === 2 ? "close" : "drain");
    await Promise.all(waits);
    assert.deepEqual([res.listenerCount("drain"), res.listenerCount("close")], [0, 0], "nothing is left behind");
  }
  res.full = false;
  assert.equal(emit("x\n"), undefined);
  Object.assign(res, { full: true, destroyed: true });
  assert.equal(emit("x\n"), undefined, "a closed response never drains: nobody may wait for it");
  assert.equal(res.written.length, 152);
});
