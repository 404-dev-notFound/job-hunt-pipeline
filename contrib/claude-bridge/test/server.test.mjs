import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";
import { SerialQueue } from "../src/queue.js";
import { hostAllowed, tokensMatch } from "../src/server.js";
import { LIMITS } from "../src/limits.js";
import { SCHEMA, TOKEN, body, makeFake, request, startBridge } from "./helpers.mjs";

let fake;
let bridge;
before(async () => {
  fake = makeFake();
  bridge = await startBridge(fake.config);
});
after(async () => {
  await bridge.close();
  fake.cleanup();
});

describe("who may talk to the bridge", () => {
  it("rejects a missing, wrong or malformed token with 401 and runs nothing", async () => {
    fake.reset();
    for (const token of [null, "wrong", "", `${TOKEN}x`, TOKEN.slice(1)]) {
      const r = await request(bridge.port, { token, body: body("hi") });
      assert.equal(r.status, 401);
    }
    const r = await request(bridge.port, { token: null, headers: { authorization: `Basic ${TOKEN}` }, body: body("hi") });
    assert.equal(r.status, 401);
    assert.equal(fake.hasCall(), false);
  });

  it("rejects non-loopback Host headers (DNS rebinding) even with the right token", async () => {
    fake.reset();
    for (const host of ["evil.example.com", `evil.example.com:${bridge.port}`, `127.0.0.1.evil.test:${bridge.port}`, "127.0.0.1:1"]) {
      const r = await request(bridge.port, { headers: { host }, body: body("hi") });
      assert.equal(r.status, 421, host);
    }
    assert.equal(fake.hasCall(), false);
  });

  it("accepts the Host names a container uses", async () => {
    for (const host of [`127.0.0.1:${bridge.port}`, `localhost:${bridge.port}`, `host.docker.internal:${bridge.port}`]) {
      const r = await request(bridge.port, { headers: { host }, body: body("hi") });
      assert.equal(r.status, 200, host);
    }
  });

  it("rejects any request that carries an Origin or Sec-Fetch-Site header (browsers always send one)", async () => {
    for (const headers of [{ origin: "http://127.0.0.1:8765" }, { origin: "null" }, { origin: "https://evil.example.com" }, { "sec-fetch-site": "cross-site" }]) {
      const r = await request(bridge.port, { headers, body: body("hi") });
      assert.equal(r.status, 403);
    }
  });

  it("answers no CORS preflight and sets no CORS headers", async () => {
    const r = await request(bridge.port, { method: "OPTIONS", headers: { origin: "https://evil.example.com", "access-control-request-method": "POST" } });
    assert.ok([403, 404, 405].includes(r.status));
    const ok = await request(bridge.port, { body: body("hi") });
    assert.equal(ok.status, 200);
  });

  it("compares tokens in constant time over equal-length digests", () => {
    assert.equal(tokensMatch(TOKEN, TOKEN), true);
    assert.equal(tokensMatch("a", TOKEN), false);
    assert.equal(tokensMatch(TOKEN.toUpperCase(), TOKEN), false);
    assert.equal(hostAllowed("[::1]:5", 5), true);
    assert.equal(hostAllowed("127.0.0.1:5", 6), false);
    assert.equal(hostAllowed(undefined, 5), false);
  });
});

describe("what a request may look like", () => {
  it("only accepts POST /v1/complete and GET /v1/status", async () => {
    assert.equal((await request(bridge.port, { method: "GET", path: "/v1/complete" })).status, 405);
    assert.equal((await request(bridge.port, { method: "POST", path: "/v1/other", body: body("hi") })).status, 404);
    assert.equal((await request(bridge.port, { method: "PUT", path: "/v1/complete", body: body("hi") })).status, 405);
  });

  it("requires application/json", async () => {
    const r = await request(bridge.port, { headers: { "content-type": "text/plain" }, body: JSON.stringify(body("hi")) });
    assert.equal(r.status, 415);
  });

  it("refuses bodies over the size cap (declared and streamed) without running anything", async () => {
    fake.reset();
    const big = JSON.stringify(body("x".repeat(LIMITS.maxRequestBytes)));
    const r = await request(bridge.port, { body: big });
    assert.equal(r.status, 413);
    assert.equal(fake.hasCall(), false);
  });

  it("validates fields strictly", async () => {
    fake.reset();
    const bad = [
      {}, body(""), body(5), { user: "x" }, { user: "x", model_tier: "huge" }, body("x", { extra: 1 }), body("x", { json_schema: [] }),
      body("x", { json_schema: { pad: "x".repeat(LIMITS.maxSchemaBytes) } }), body("x", { max_output_tokens: 0 }), body("x", { max_output_tokens: 1e9 }),
      body("x", { max_output_tokens: 1.5 }), body("x", { system: 5 }), body("x", { system: "s".repeat(LIMITS.maxSystemChars + 1) }),
      body("x", { model: "opus" }), body("x", { flags: ["--dangerously-skip-permissions"] }),
    ];
    for (const payload of bad) {
      const r = await request(bridge.port, { body: payload });
      assert.equal(r.status, 400, JSON.stringify(payload).slice(0, 80));
    }
    assert.equal((await request(bridge.port, { body: "{not json" })).status, 400);
    assert.equal(fake.hasCall(), false);
  });

  it("answers a good request with the structured result", async () => {
    const r = await request(bridge.port, { body: body("classify", { json_schema: SCHEMA, max_output_tokens: 100 }) });
    assert.equal(r.status, 200);
    assert.equal(r.data.ok, true);
    assert.deepEqual(r.data.structured, { verdict: "yes", reason: "fine" });
    assert.equal(r.data.usage.output_tokens, 12);
  });
});

describe("errors reach the caller as kinds", () => {
  it("429 for the subscription limit, 502 for a missing login, 504 for a timeout", async () => {
    const limit = await request(bridge.port, { body: body("[[FAKE:limit]]") });
    assert.deepEqual([limit.status, limit.data.error_kind], [429, "rate_limited"]);
    const auth = await request(bridge.port, { body: body("[[FAKE:auth]]") });
    assert.deepEqual([auth.status, auth.data.error_kind], [502, "not_logged_in"]);
    assert.match(auth.data.message, /Run `claude` once on the host/);
    const short = await startBridge({ ...fake.config, timeoutMs: 800 });
    const slow = await request(short.port, { body: body("[[FAKE:hang]]") });
    assert.deepEqual([slow.status, slow.data.error_kind], [504, "timeout"]);
    await short.close();
  });

  it("answers 503 busy when the queue is full and keeps serving afterwards", async () => {
    const calls = Array.from({ length: LIMITS.maxQueued + 3 }, () => request(bridge.port, { body: body("[[FAKE:slow]]") }));
    const results = await Promise.all(calls);
    const statuses = results.map((r) => r.status);
    assert.ok(statuses.filter((s) => s === 200).length >= LIMITS.maxQueued + 1);
    assert.ok(statuses.includes(503), "someone must have been refused");
    assert.equal(results.find((r) => r.status === 503).data.error_kind, "busy");
    assert.equal((await request(bridge.port, { body: body("again") })).status, 200);
  });

  it("runs one claude at a time", async () => {
    const queue = new SerialQueue(4);
    let active = 0;
    let peak = 0;
    const job = async () => {
      active += 1;
      peak = Math.max(peak, active);
      await new Promise((resolve) => setTimeout(resolve, 20));
      active -= 1;
    };
    await Promise.all([1, 2, 3, 4].map(() => queue.run(job)));
    assert.equal(peak, 1);
  });
});

describe("status", () => {
  it("reports login state and plan without an e-mail address or organisation id", async () => {
    const r = await request(bridge.port, { method: "GET", path: "/v1/status" });
    assert.equal(r.status, 200);
    assert.deepEqual([r.data.logged_in, r.data.plan], [true, "pro"]);
    assert.doesNotMatch(r.text, /example\.com|org-example|person/);
  });

  it("needs the token too", async () => {
    assert.equal((await request(bridge.port, { method: "GET", path: "/v1/status", token: null })).status, 401);
  });

  it("says logged_in false when the CLI is logged out", async () => {
    const f = makeFake();
    f.logOut();
    const b = await startBridge(f.config);
    const r = await request(b.port, { method: "GET", path: "/v1/status" });
    assert.equal(r.data.logged_in, false);
    await b.close();
    f.cleanup();
  });
});

describe("logging", () => {
  it("never logs request text, system text, schema, token or model output", async () => {
    const f = makeFake();
    const b = await startBridge(f.config);
    await request(b.port, { body: body("PRIVATE-CV-TEXT-123", { system: "PRIVATE-SYSTEM-456", json_schema: { type: "object", title: "PRIVATE-SCHEMA-789" } }) });
    await request(b.port, { token: "wrong-token-value", body: body("x") });
    const log = b.logs.join("\n");
    assert.match(log, /POST \/v1\/complete 200 ok \d+ms/);
    for (const secret of ["PRIVATE-CV-TEXT", "PRIVATE-SYSTEM", "PRIVATE-SCHEMA", TOKEN, "wrong-token-value", "hello", "verdict"]) assert.ok(!log.includes(secret), secret);
    await b.close();
    f.cleanup();
  });
});
