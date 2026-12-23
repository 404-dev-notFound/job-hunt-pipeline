// Builds the environment of the `claude` child process from an ALLOW-LIST. Everything not listed is dropped,
// so ANTHROPIC_API_KEY (which would make the CLI bill the API instead of the subscription), proxies, base-URL
// overrides, CLAUDE_CODE_* switches and any *_API_KEY / *TOKEN / *SECRET never reach the child.

const ALLOWED = new Set([
  "PATH",
  "PATHEXT",
  "HOME",
  "USERPROFILE",
  "HOMEDRIVE",
  "HOMEPATH",
  "SYSTEMROOT",
  "WINDIR",
  "COMSPEC",
  "APPDATA", // Windows: some tools read it; the CLI login itself lives under the user profile
  "LOCALAPPDATA",
  "LANG",
  "LC_ALL",
  "CLAUDE_CONFIG_DIR", // the operator's own choice of where THEIR login lives
]);

// Even an allow-listed name is dropped when it looks like a secret, a proxy or an Anthropic/Claude Code override.
const FORBIDDEN = /(API_KEY|TOKEN|SECRET|PASSWORD|PROXY|ANTHROPIC|CLAUDE_CODE|CLAUDECODE|BEDROCK|VERTEX|FOUNDRY)/i;

/** Fixed variables we add. They only reduce what the CLI does: no telemetry, no updates, no memory, no CLAUDE.md. */
const FIXED = Object.freeze({
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_AUTO_MEMORY: "1",
  CLAUDE_CODE_DISABLE_CLAUDE_MDS: "1",
  CLAUDE_CODE_SKIP_PROMPT_HISTORY: "1",
  CLAUDE_CODE_SAFE_MODE: "1",
  CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS: "1",
});

/**
 * @param {Record<string, string | undefined>} parentEnv
 * @param {{ scratchDir: string, maxOutputTokens?: number }} options
 * @returns {Record<string, string>}
 */
export function buildChildEnv(parentEnv, { scratchDir, maxOutputTokens }) {
  const env = {};
  for (const [name, value] of Object.entries(parentEnv)) {
    if (value === undefined) continue;
    const key = name.toUpperCase();
    if (!ALLOWED.has(key) || FORBIDDEN.test(name)) continue;
    env[name] = value;
  }
  // Temp files of the CLI land in the scratch directory, which is deleted afterwards.
  env.TEMP = scratchDir;
  env.TMP = scratchDir;
  env.TMPDIR = scratchDir;
  Object.assign(env, FIXED);
  if (Number.isInteger(maxOutputTokens)) env.CLAUDE_CODE_MAX_OUTPUT_TOKENS = String(maxOutputTokens);
  return env;
}
