import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { after, describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { buildArgs, checkModelAlias } from "../src/args.js";
import { isPrivateIpv4, parseArgs } from "../src/cli.js";
import { buildChildEnv } from "../src/env.js";
import { checkCliVersion, compareVersions, parseVersion } from "../src/info.js";
import { parseCliResult } from "../src/parse.js";
import { makeFake } from "./helpers.mjs";

const CLI = fileURLToPath(new URL("../src/cli.js", import.meta.url));
const fakes = [];
after(() => fakes.forEach((f) => f.cleanup()));

describe("command line", () => {
  it("defaults to loopback, the documented port and haiku/sonnet/sonnet", () => {
    const a = parseArgs([]);
    assert.deepEqual([a.bind, a.port, a.models.triage, a.models.score, a.models.tailor], ["127.0.0.1", 47821, "haiku", "sonnet", "sonnet"]);
  });

  it("refuses a public bind address, a bad port, a bad timeout and unknown arguments", () => {
    for (const bad of [["--bind", "0.0.0.0"], ["--bind", "8.8.8.8"], ["--bind", "example.com"], ["--port", "70000"], ["--port", "x"], ["--timeout-s", "1"], ["--timeout-s", "9999"], ["--nope"], ["--port"], ["--model-triage", "--bare"], ["--model-score", "a b"], ["--model-tailor", "x;y"]]) {
      assert.throws(() => parseArgs(bad), undefined, bad.join(" "));
    }
    assert.equal(parseArgs(["--bind", "172.17.0.1"]).bind, "172.17.0.1");
    assert.equal(isPrivateIpv4("172.32.0.1"), false);
    assert.equal(isPrivateIpv4("192.168.1.5"), true);
  });

  it("prints usage and exits 0 for --help, and exits 3 when claude cannot be started", () => {
    assert.equal(spawnSync(process.execPath, [CLI, "--help"], { encoding: "utf8" }).status, 0);
    const missing = spawnSync(process.execPath, [CLI, "--claude-bin", "definitely-not-a-command-jhp"], { encoding: "utf8" });
    assert.equal(missing.status, 3);
    assert.match(missing.stderr, /could not be started/);
  });

  it("refuses a claude older than the verified version, and reads the version of a good one", async () => {
    const f = makeFake();
    fakes.push(f);
    assert.deepEqual(await checkCliVersion(f.config), { ok: true, version: "2.1.357" });
    assert.equal(compareVersions(parseVersion("2.1.356 (Claude Code)"), parseVersion("2.1.357")), -1);
    assert.equal(parseVersion("nonsense"), null);
  });
});

describe("pure helpers", () => {
  it("never builds argv with a bypass flag, --bare or request text", () => {
    const argv = buildArgs({ model: "haiku", tier: "triage", schemaJson: "{}", systemFile: "/tmp/x/system.txt" });
    for (const forbidden of ["--bare", "--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "--permission-mode", "--allowedTools", "--add-dir", "--mcp-config", "--plugin-dir", "--settings", "--agents", "--resume", "--continue"]) {
      assert.ok(!argv.includes(forbidden), forbidden);
    }
    assert.ok(argv.every((a) => typeof a === "string"));
    assert.throws(() => checkModelAlias("--bare"));
  });

  it("allows only the documented environment names and adds the fixed hardening variables", () => {
    const env = buildChildEnv({ PATH: "p", Path: "q", ANTHROPIC_API_KEY: "k", FOO: "1", CLAUDE_CONFIG_DIR: "/c", LANG: "C" }, { scratchDir: "/s" });
    assert.equal(env.ANTHROPIC_API_KEY, undefined);
    assert.equal(env.FOO, undefined);
    assert.equal(env.CLAUDE_CONFIG_DIR, "/c");
    assert.equal(env.PATH, "p");
    assert.equal(env.TMPDIR, "/s");
    assert.equal(env.CLAUDE_CODE_SAFE_MODE, "1");
  });

  it("counts negative or fractional usage values as zero or whole numbers", () => {
    const out = parseCliResult(JSON.stringify({ type: "result", is_error: false, result: "x", usage: { input_tokens: -5, output_tokens: 3.9 }, total_cost_usd: "free" }), 0, { expectStructured: false });
    assert.deepEqual(out.usage, { input_tokens: 0, output_tokens: 3, cache_read_tokens: 0, cache_write_tokens: 0 });
    assert.equal(out.notional_cost_usd, undefined);
  });
});
