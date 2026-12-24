// A fake `claude` for tests. It emulates the CLI's JSON output. What it does is chosen by a marker in the prompt
// (stdin), because the bridge scrubs the environment, so env vars cannot steer it. It records what it was given
// to `last-call.json` next to this file (tests copy the file into a temp dir first).
import { spawn } from "node:child_process";
import { appendFileSync, existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const argv = process.argv.slice(2);
const out = (value) => process.stdout.write(typeof value === "string" ? value : JSON.stringify(value));

if (argv[0] === "--version") {
  out("2.1.357 (Claude Code)\n");
  process.exit(0);
}
if (argv[0] === "auth" && argv[1] === "status") {
  const loggedIn = !existsSync(join(here, "logged-out"));
  out({ loggedIn, authMethod: loggedIn ? "claude.ai" : "none", email: "person@example.com", orgId: "org-example", subscriptionType: loggedIn ? "pro" : undefined });
  process.exit(loggedIn ? 0 : 1);
}

let prompt = "";
process.stdin.setEncoding("utf8");
for await (const chunk of process.stdin) prompt += chunk;

const flag = (name) => {
  const i = argv.indexOf(name);
  return i >= 0 ? argv[i + 1] : undefined;
};
const systemFile = flag("--system-prompt-file");
writeFileSync(
  join(here, "last-call.json"),
  JSON.stringify({
    argv,
    cwd: process.cwd(),
    env: process.env,
    stdin: prompt,
    system: systemFile && existsSync(systemFile) ? readFileSync(systemFile, "utf8") : null,
    cwdFiles: readdirSync(process.cwd()),
  }),
);

appendFileSync(join(here, "calls.log"), "run\n"); // one line per model run (not for --version or auth status)
const marker = /\[\[FAKE:([a-z_]+)\]\]/.exec(prompt)?.[1] ?? "ok";
const base = {
  type: "result",
  subtype: "success",
  is_error: false,
  num_turns: 1,
  total_cost_usd: 0.0003,
  usage: { input_tokens: 2, cache_creation_input_tokens: 600, cache_read_input_tokens: 100, output_tokens: 12 },
  permission_denials: [],
};
const schema = flag("--json-schema");

switch (marker) {
  case "ok":
    out(schema ? { ...base, num_turns: 2, result: '{"verdict":"yes"}', structured_output: { verdict: "yes", reason: "fine" } } : { ...base, result: "hello" });
    break;
  case "limit":
    out({ ...base, is_error: true, api_error_status: 429, result: "You've hit your limit. Your usage limit resets at 5pm." });
    process.exitCode = 1;
    break;
  case "overloaded":
    out({ ...base, is_error: true, api_error_status: 529, result: "Overloaded" });
    process.exitCode = 1;
    break;
  case "auth":
    out({ ...base, is_error: true, api_error: "no_credential", result: "Not logged in · Please run /login" });
    process.exitCode = 1;
    break;
  case "garbage":
    out("this is not json");
    break;
  case "wrongshape":
    out({ type: "result", is_error: false, result: "x", structured_output: "a string, not an object" });
    break;
  case "nostructured":
    out({ ...base, result: "text only" });
    break;
  case "denied":
    out({ ...base, permission_denials: [{ tool_name: "Bash" }], result: "x", structured_output: { a: 1 } });
    break;
  case "maxretries":
    out({ ...base, subtype: "error_max_structured_output_retries", is_error: true, result: "" });
    process.exitCode = 1;
    break;
  case "maxtokens":
    out({ ...base, is_error: true, api_error: "max_output_tokens", result: "API Error: Claude's response exceeded the 400 output token maximum." });
    process.exitCode = 1;
    break;
  case "crash":
    process.stderr.write("boom: secret-looking text sk-ant-not-a-real-key\n");
    process.exitCode = 3;
    break;
  case "huge":
    for (let i = 0; i < 40; i += 1) process.stdout.write("x".repeat(64 * 1024));
    break;
  case "hang": {
    const kid = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], { stdio: "ignore" });
    writeFileSync(join(here, "grandchild.pid"), String(kid.pid));
    setInterval(() => {}, 1000);
    break;
  }
  case "slow":
    await new Promise((resolve) => setTimeout(resolve, 400));
    out({ ...base, result: "slow ok" });
    break;
  default:
    out({ ...base, result: `unknown marker ${marker}` });
}
