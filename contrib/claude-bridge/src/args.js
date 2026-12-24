// The argv of the `claude` child. An ARRAY, never a shell string. No request text is ever in it: the user turn goes
// through stdin, the system turn through a file in the scratch directory. The only request-derived values are the
// tier (mapped to a fixed model alias), the output-token cap (a validated integer, passed as an env var) and the
// JSON schema (re-serialised from a parsed object and size-capped), which sits behind its own flag as one element.
import { DEFAULT_EFFORT, LIMITS } from "./limits.js";

const MODEL_ALIAS = /^[a-z0-9][a-z0-9._-]{0,39}$/i;

export function checkModelAlias(value) {
  if (typeof value !== "string" || !MODEL_ALIAS.test(value)) throw new Error(`not a usable model alias: ${JSON.stringify(value)}`);
  return value;
}

/**
 * Flags, each verified against `claude --help` / the CLI reference on 2.1.357 (see docs/CLAUDE_BRIDGE.md):
 *  -p --output-format json   one JSON result object on stdout
 *  --safe-mode               no CLAUDE.md, skills, plugins, hooks, MCP servers, commands, agents, memory, LSP
 *  --tools ""                no built-in tools at all
 *  --disallowedTools mcp__*  belt and braces: no MCP tool even if one were configured
 *  --strict-mcp-config       load no MCP servers (none are passed)
 *  --setting-sources ""      load no user, project or local settings file (an `env` block in ~/.claude/settings.json,
 *                            e.g. ANTHROPIC_API_KEY or ANTHROPIC_BASE_URL, still applied under --safe-mode alone)
 *  --disable-slash-commands  no skills or commands
 *  --permission-prompts none anything that would ask for permission is denied (nobody answers)
 *  --no-session-persistence  nothing saved to disk
 * Never used: --bare (ignores the subscription login), any permission-bypass flag, --dangerously-*, --allowedTools.
 *
 * @param {{ model: string, tier: "triage"|"score"|"tailor", schemaJson?: string, systemFile?: string }} p
 */
export function buildArgs({ model, tier, schemaJson, systemFile }) {
  const args = [
    "-p",
    "--output-format", "json",
    "--safe-mode",
    "--tools", "",
    "--disallowedTools", "mcp__*",
    "--strict-mcp-config",
    "--setting-sources", "",
    "--disable-slash-commands",
    "--permission-prompts", "none",
    "--no-session-persistence",
    "--model", checkModelAlias(model),
    "--effort", DEFAULT_EFFORT[tier],
    "--max-turns", String(schemaJson === undefined ? LIMITS.maxTurnsText : LIMITS.maxTurnsWithSchema),
  ];
  if (systemFile !== undefined) args.push("--system-prompt-file", systemFile);
  if (schemaJson !== undefined) args.push("--json-schema", schemaJson);
  return args;
}
