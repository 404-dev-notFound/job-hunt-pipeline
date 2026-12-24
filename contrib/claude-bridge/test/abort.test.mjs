import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import http from "node:http";
import { after, describe, it } from "node:test";
import { buildArgs } from "../src/args.js";
import { runClaude } from "../src/runner.js";
import { TOKEN, body, makeFake, request, startBridge } from "./helpers.mjs";

const fakes = [];
const fake = () => {
  const f = makeFake();
  fakes.push(f);
  return f;
};
after(() => fakes.forEach((f) => f.cleanup()));
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** POST that hangs up after `ms` without waiting for the answer. */
function postAndHangUp(port, payload, ms) {
  return new Promise((resolve) => {
    const text = JSON.stringify(payload);
    const req = http.request({ host: "127.0.0.1", port, method: "POST", path: "/v1/complete", headers: { host: `127.0.0.1:${port}`, authorization: `Bearer ${TOKEN}`, "content-type": "application/json", "content-length": Buffer.byteLength(text) } });
    req.on("error", () => {});
    req.end(text);
    setTimeout(() => { req.destroy(); resolve(); }, ms);
  });
}

const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

describe("a caller that goes away leaves no work behind", { timeout: 30_000 }, () => {
  it("kills the running claude (and what it started) when the client hangs up", async () => {
    const f = fake();
    const b = await startBridge(f.config);
    await postAndHangUp(b.port, body("[[FAKE:hang]]"), 600);
    const pid = f.grandchildPid();
    await pause(1500);
    assert.equal(alive(pid), false, "the grandchild must be dead after the hang-up");
    assert.equal(f.runs(), 1);
    await b.close();
  });

  it("drops queued requests whose client hung up: they never start a claude", async () => {
    const f = fake();
    const b = await startBridge(f.config);
    const first = request(b.port, { body: body("[[FAKE:slow]]") });
    await pause(100);
    await Promise.all([postAndHangUp(b.port, body("queued one"), 100), postAndHangUp(b.port, body("queued two"), 100)]);
    assert.equal((await first).status, 200);
    await pause(800);
    assert.equal(f.runs(), 1, "only the first request may have started a claude");
    await b.close();
  });

  it("still answers a client that stays", async () => {
    const f = fake();
    const b = await startBridge(f.config);
    assert.equal((await request(b.port, { body: body("hello") })).status, 200);
    assert.equal(f.runs(), 1);
    await b.close();
  });
});

describe("the caller's deadline", () => {
  it("is honoured: a call with deadline_s ends as `timeout` before the bridge's own limit, with exactly one claude run", async () => {
    const f = fake();
    const started = Date.now();
    const out = await runClaude({ user: "[[FAKE:hang]]", model_tier: "triage", max_output_tokens: 100, deadline_s: 1 }, f.config);
    assert.equal(out.error_kind, "timeout");
    assert.ok(Date.now() - started < 8000, "must not wait for the 20 s config limit");
    assert.equal(f.runs(), 1);
  });

  it("is validated as a whole number of seconds in range", async () => {
    const f = fake();
    const b = await startBridge(f.config);
    for (const deadline_s of [0, 1, 4, 601, 5.5, "9", null]) assert.equal((await request(b.port, { body: body("x", { deadline_s }) })).status, 400, String(deadline_s));
    assert.equal((await request(b.port, { body: body("x", { deadline_s: 30 }) })).status, 200);
    await b.close();
  });
});

describe("settings sources", { timeout: 30_000 }, () => {
  it("passes --setting-sources with the empty string so a settings.json `env` block cannot redirect the CLI", () => {
    const argv = buildArgs({ model: "haiku", tier: "triage" });
    assert.equal(argv[argv.indexOf("--setting-sources") + 1], "");
    assert.ok(argv.includes("--safe-mode"));
  });

  it("leaves nothing behind in the scratch directory when aborted", async () => {
    const f = fake();
    const b = await startBridge(f.config);
    await postAndHangUp(b.port, body("[[FAKE:hang]]"), 500);
    await pause(1500);
    assert.equal(existsSync(f.lastCall().cwd), false);
    await b.close();
  });
});
