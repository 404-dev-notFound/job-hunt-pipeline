// REAL claude CLI, ONE tiny call on your subscription. Skipped unless JHP_CLAUDE_CLI_SMOKE=1.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { DEFAULT_MODELS } from "../src/limits.js";
import { runClaude } from "../src/runner.js";

const enabled = process.env.JHP_CLAUDE_CLI_SMOKE === "1";

describe("real claude CLI", { skip: !enabled && "set JHP_CLAUDE_CLI_SMOKE=1 to run (uses a few hundred tokens of your plan)" }, () => {
  it("answers one tiny structured request with the bridge's exact flags", async () => {
    const config = { command: { file: "claude", prefixArgs: [] }, models: { ...DEFAULT_MODELS }, timeoutMs: 120_000, parentEnv: process.env };
    const schema = { type: "object", properties: { verdict: { type: "string", enum: ["yes", "no"] } }, required: ["verdict"], additionalProperties: false };
    const out = await runClaude({ system: "Answer through the required schema only.", user: "Is water wet? yes or no.", json_schema: schema, max_output_tokens: 64, model_tier: "triage" }, config);
    assert.equal(out.ok, true, JSON.stringify(out));
    assert.ok(["yes", "no"].includes(out.structured.verdict));
    assert.ok(out.usage.output_tokens > 0);
  });
});
