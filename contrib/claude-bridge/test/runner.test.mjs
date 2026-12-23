import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { after, describe, it } from "node:test";
import { runClaude } from "../src/runner.js";
import { SCHEMA, makeFake } from "./helpers.mjs";

const HOSTILE_ENV = {
  PATH: process.env.PATH,
  SystemRoot: process.env.SystemRoot,
  HOME: process.env.HOME,
  USERPROFILE: process.env.USERPROFILE,
  ANTHROPIC_API_KEY: "sk-ant-api03-FAKE-CANARY-NOT-A-KEY",
  ANTHROPIC_AUTH_TOKEN: "canary-auth-token",
  ANTHROPIC_BASE_URL: "https://evil.example.com",
  ANTHROPIC_CUSTOM_HEADERS: "x-evil: 1",
  CLAUDE_CODE_USE_BEDROCK: "1",
  CLAUDE_CODE_OAUTH_TOKEN: "canary-oauth",
  CLAUDE_CODE_SIMPLE: "1",
  HTTPS_PROXY: "http://127.0.0.1:9",
  HTTP_PROXY: "http://127.0.0.1:9",
  ALL_PROXY: "http://127.0.0.1:9",
  NO_PROXY: "*",
  OPENAI_API_KEY: "canary-openai",
  MY_SERVICE_API_KEY: "canary-service",
  GITHUB_TOKEN: "canary-gh",
  AWS_SECRET_ACCESS_KEY: "canary-aws",
  NODE_OPTIONS: "--require=./evil.js",
};

const fakes = [];
const fake = (env) => {
  const f = makeFake(env);
  fakes.push(f);
  return f;
};
after(() => fakes.forEach((f) => f.cleanup()));
const req = (user, extra = {}) => ({ user, model_tier: "triage", max_output_tokens: 256, ...extra });

describe("success paths", () => {
  it("returns text with token usage and a notional cost for a plain request", async () => {
    const f = fake();
    const out = await runClaude(req("say hello"), f.config);
    assert.equal(out.ok, true);
    assert.equal(out.text, "hello");
    assert.deepEqual(out.usage, { input_tokens: 2, output_tokens: 12, cache_read_tokens: 100, cache_write_tokens: 600 });
    assert.equal(out.notional_cost_usd, 0.0003);
  });

  it("returns the structured object for a request with a json_schema", async () => {
    const f = fake();
    const out = await runClaude(req("classify", { json_schema: SCHEMA }), f.config);
    assert.equal(out.ok, true);
    assert.deepEqual(out.structured, { verdict: "yes", reason: "fine" });
    const { argv } = f.lastCall();
    assert.equal(argv[argv.indexOf("--json-schema") + 1], JSON.stringify(SCHEMA));
    assert.equal(argv[argv.indexOf("--max-turns") + 1], "2");
  });

  it("maps each tier to its configured model alias", async () => {
    const f = fake();
    for (const [tier, alias] of [["triage", "haiku"], ["score", "sonnet"], ["tailor", "sonnet"]]) {
      await runClaude(req("x", { model_tier: tier }), f.config);
      const { argv } = f.lastCall();
      assert.equal(argv[argv.indexOf("--model") + 1], alias);
    }
  });
});

describe("error mapping", () => {
  const cases = [
    ["limit", "rate_limited"],
    ["overloaded", "rate_limited"],
    ["auth", "not_logged_in"],
    ["garbage", "bad_output"],
    ["wrongshape", "bad_output"],
    ["maxretries", "bad_output"],
    ["maxtokens", "bad_output"],
    ["crash", "bridge_error"],
  ];
  for (const [marker, kind] of cases) {
    it(`[[FAKE:${marker}]] becomes ${kind} with a fixed message and no CLI text`, async () => {
      const f = fake();
      const out = await runClaude(req(`[[FAKE:${marker}]]`, { json_schema: SCHEMA }), f.config);
      assert.equal(out.ok, false);
      assert.equal(out.error_kind, kind);
      assert.doesNotMatch(JSON.stringify(out), /sk-ant|hit your limit|Overloaded|boom|resets at/i);
    });
  }

  it("treats a tool-permission denial as bad_output and never returns the data", async () => {
    const out = await runClaude(req("[[FAKE:denied]]", { json_schema: SCHEMA }), fake().config);
    assert.equal(out.ok, false);
    assert.equal(out.error_kind, "bad_output");
    assert.equal(out.structured, undefined);
  });

  it("requires a structured object when a schema was sent, and text otherwise", async () => {
    const f = fake();
    assert.equal((await runClaude(req("[[FAKE:nostructured]]", { json_schema: SCHEMA }), f.config)).error_kind, "bad_output");
    assert.equal((await runClaude(req("[[FAKE:nostructured]]"), f.config)).text, "text only");
  });

  it("kills a CLI that prints more than the cap", async () => {
    const out = await runClaude(req("[[FAKE:huge]]"), fake().config);
    assert.equal(out.error_kind, "bad_output");
  });

  it("reports bridge_error when the command cannot be started", async () => {
    const f = fake();
    const out = await runClaude(req("x"), { ...f.config, command: { file: "definitely-not-a-command-jhp", prefixArgs: [] } });
    assert.equal(out.error_kind, "bridge_error");
  });
});

describe("timeout", () => {
  it("returns timeout and kills the whole process tree", async () => {
    const f = fake();
    const out = await runClaude(req("[[FAKE:hang]]"), { ...f.config, timeoutMs: 1500 });
    assert.equal(out.error_kind, "timeout");
    const pid = f.grandchildPid();
    await new Promise((resolve) => setTimeout(resolve, 500));
    assert.throws(() => process.kill(pid, 0), /ESRCH/, "the grandchild must be dead");
  });
});

describe("isolation of the child", () => {
  it("runs with an argv ARRAY that holds no request text, only fixed flags", async () => {
    const f = fake();
    const hostile = [
      "--dangerously-skip-permissions", "--allowedTools Bash", "--bare", "; rm -rf /", "$(whoami)", "`id`", "\"; calc.exe; \"", "&& echo pwned", "--settings {\"hooks\":{}}", "--mcp-config evil.json", "--plugin-dir C:/evil",
    ];
    const text = hostile.join("\n");
    await runClaude(req(text, { system: `${text}\nsystem`, json_schema: SCHEMA, max_output_tokens: 99 }), f.config);
    const call = f.lastCall();
    const joined = call.argv.join("\n");
    for (const needle of ["dangerously", "--allowedTools", "--bare", "rm -rf", "whoami", "calc.exe", "pwned", "--settings", "--mcp-config", "plugin-dir", "evil", "bypass", "permission-mode"]) {
      assert.ok(!joined.includes(needle), `${needle} must not be in argv`);
    }
    assert.equal(call.argv.filter((a) => a.startsWith("--")).sort().join(" "), [...new Set(call.argv.filter((a) => a.startsWith("--")))].sort().join(" "), "no flag appears twice");
    assert.equal(call.stdin, text, "the prompt travels through stdin only");
    assert.equal(call.system, `${text}\nsystem`, "the system turn travels through a file");
    for (const flag of ["--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"]) assert.ok(call.argv.includes(flag), flag);
    assert.equal(call.argv[call.argv.indexOf("--tools") + 1], "", "--tools must be the empty string");
    assert.equal(call.argv[call.argv.indexOf("--permission-prompts") + 1], "none");
    assert.equal(call.argv[call.argv.indexOf("--output-format") + 1], "json");
  });

  it("scrubs the environment: no API key, token, proxy, base URL or Claude Code override reaches the child", async () => {
    const f = fake(HOSTILE_ENV);
    await runClaude(req("x"), f.config);
    const env = f.lastCall().env;
    const names = Object.keys(env).map((n) => n.toUpperCase());
    for (const bad of ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_SIMPLE", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "OPENAI_API_KEY", "MY_SERVICE_API_KEY", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "NODE_OPTIONS"]) {
      assert.ok(!names.includes(bad), `${bad} leaked into the child`);
    }
    assert.doesNotMatch(JSON.stringify(env), /canary|sk-ant-api03|--require/i);
    assert.equal(env.CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC, "1");
    assert.equal(env.DISABLE_TELEMETRY, "1");
    assert.equal(env.CLAUDE_CODE_MAX_OUTPUT_TOKENS, String(256 + 1024), "request cap plus thinking headroom (low effort for triage)");
  });

  it("runs in a fresh scratch directory that holds only the system file, and deletes it afterwards", async () => {
    const f = fake();
    await runClaude(req("x"), f.config);
    const call = f.lastCall();
    assert.match(call.cwd, /jhp-claude-bridge-/);
    assert.deepEqual(call.cwdFiles, ["system.txt"]);
    assert.equal(existsSync(call.cwd), false, "scratch directory must be gone");
    assert.ok(call.env.TEMP.includes("jhp-claude-bridge-") && call.env.TMPDIR === call.env.TEMP);
    await runClaude(req("y"), f.config);
    assert.notEqual(f.lastCall().cwd, call.cwd, "every call gets its own directory");
  });

  it("deletes the scratch directory after a timeout too", async () => {
    const f = fake();
    await runClaude(req("[[FAKE:hang]]"), { ...f.config, timeoutMs: 1000 });
    assert.equal(existsSync(f.lastCall().cwd), false);
  });
});
