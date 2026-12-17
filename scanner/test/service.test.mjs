import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createScanner, loadToken, tokenMatches } from "../service.mjs";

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
