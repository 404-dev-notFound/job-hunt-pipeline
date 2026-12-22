import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { proxyProblem, parseArgs } from "../src/cli.js";
import { Pacer } from "../src/pacing.js";
import { run, EXIT } from "../src/run.js";
import { fakes, FakeResponse, fixture } from "./helpers.mjs";

const CLI = fileURLToPath(new URL("../src/cli.js", import.meta.url));
const TOKEN = "jhp_it_" + "C".repeat(43);
const cli = (args, env = {}) => spawnSync(process.execPath, [CLI, ...args], {
  env: { PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, JHP_INGEST_TOKEN: TOKEN, ...env }, encoding: "utf8", timeout: 20000,
});

test("the warning is printed on every start, the tool refuses without the flag, and the token never appears in output", () => {
  const result = cli(["--location", "Example City", "--query", "ml engineer"]);
  assert.equal(result.status, EXIT.REFUSED);
  assert.match(result.stderr, /WARNING \(read this\)/);
  assert.match(result.stderr, /against LinkedIn's Terms of Service/);
  assert.match(result.stderr, /Off by default/);
  assert.ok(!(result.stdout + result.stderr).includes(TOKEN));
});

test("--help shows the warning and the limits", () => {
  const result = cli(["--help"]);
  assert.equal(result.status, EXIT.OK);
  assert.match(result.stdout, /WARNING/);
  assert.match(result.stdout, /20 details per run/);
});

test("bad arguments are refused with usage, never silently ignored", () => {
  for (const args of [["--nonsense"], ["--query"], ["--jobage", "0", "--location", "x", "--query", "y"], ["--remote", "moon"]]) {
    const result = cli(args);
    assert.equal(result.status, EXIT.REFUSED, args.join(" "));
  }
  assert.throws(() => parseArgs(["--jobage", "1.5"]));
});

test("a proxy that would carry the ingest token is refused", () => {
  assert.match(proxyProblem({ NODE_USE_ENV_PROXY: "1", HTTP_PROXY: "http://proxy.example.net:3128" }), /token would travel/);
  assert.equal(proxyProblem({ NODE_USE_ENV_PROXY: "1", HTTP_PROXY: "http://proxy.example.net:3128", NO_PROXY: "127.0.0.1,localhost" }), null);
  assert.equal(proxyProblem({ HTTP_PROXY: "http://proxy.example.net:3128" }), null, "Node ignores HTTP_PROXY unless NODE_USE_ENV_PROXY is on");
  const result = cli(["--location", "x", "--query", "y", "--i-accept-the-risk"], { NODE_USE_ENV_PROXY: "1", HTTP_PROXY: "http://proxy.example.net:3128" });
  assert.equal(result.status, EXIT.REFUSED);
  assert.ok(!result.stderr.includes(TOKEN));
});

const options = () => ({ queries: ["ml engineer"], location: "Example City", accepted: true, token: TOKEN, appBase: "http://127.0.0.1:8765",
  statePath: join(mkdtempSync(join(tmpdir(), "jhp-guest-")), "state.json") });
const linkedinOk = (url) => new FakeResponse(200, url.includes("/seeMoreJobPostings/") ? fixture("search.html") : fixture("detail.html"));

test("every LinkedIn request goes through the pacer: 8-15 s before each request except the first", async () => {
  const f = fakes({ linkedin: linkedinOk });
  const sleeps = [];
  let n = 0;
  const pacer = new Pacer({ sleep: async (ms) => sleeps.push(ms), rng: () => [0, 0.5, 0.999][n++ % 3] });
  const logs = [];
  const result = await run(options(), { fetchFn: f.fetchFn, appFetch: f.appFetch, pacer, now: () => 1_800_000_000_000, log: (m) => logs.push(m) });
  assert.equal(result.exit, EXIT.OK);
  assert.ok(f.calls.linkedin.length >= 3);
  assert.equal(pacer.requests, f.calls.linkedin.length, "no LinkedIn request bypasses the pacer");
  assert.equal(sleeps.length, f.calls.linkedin.length - 1);
  assert.ok(sleeps.every((ms) => ms >= 8000 && ms <= 15000), sleeps.join(","));
  assert.ok(![...logs, result.message, JSON.stringify(result)].some((line) => line.includes(TOKEN)), "the token is never logged");
});

test("the token never reaches LinkedIn", async () => {
  const f = fakes({ linkedin: linkedinOk });
  await run(options(), { fetchFn: f.fetchFn, appFetch: f.appFetch, pacer: f.pacer, now: () => 1_800_000_000_000 });
  assert.ok(!JSON.stringify(f.calls.linkedin).includes(TOKEN));
});
