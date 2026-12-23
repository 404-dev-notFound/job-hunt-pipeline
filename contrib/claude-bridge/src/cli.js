#!/usr/bin/env node
// EXPERIMENTAL and OFF BY DEFAULT. Starts the loopback bridge between the job-hunt app and YOUR logged-in `claude` CLI.
import { randomBytes } from "node:crypto";
import net from "node:net";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { checkModelAlias } from "./args.js";
import { checkCliVersion } from "./info.js";
import { DEFAULT_MODELS, DEFAULT_PORT, LIMITS, VERIFIED_CLI_VERSION } from "./limits.js";
import { createBridge } from "./server.js";

const USAGE = `usage: node src/cli.js [--port <n>|0] [--bind <ip>] [--timeout-s <n>] [--claude-bin <path>]
                       [--model-triage <alias>] [--model-score <alias>] [--model-tailor <alias>]
defaults: port ${DEFAULT_PORT} (0 = a random free port), bind 127.0.0.1, timeout ${LIMITS.defaultTimeoutS} s, models haiku / sonnet / sonnet.
--bind accepts 127.0.0.1, ::1 or a private IPv4 address (only for Linux Docker, see docs/CLAUDE_BRIDGE.md).`;

const WARNING = `EXPERIMENTAL. This runs your own logged-in claude CLI for the job-hunt app, on this computer.
Your subscription's usage limits apply. Nothing is stored. Stop it with Ctrl+C.`;

export function isPrivateIpv4(address) {
  if (net.isIPv4(address) === false) return false;
  const [a, b] = address.split(".").map(Number);
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
}

export function parseArgs(argv) {
  const out = { port: DEFAULT_PORT, bind: "127.0.0.1", timeoutS: LIMITS.defaultTimeoutS, claudeBin: "claude", models: { ...DEFAULT_MODELS } };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const value = () => {
      const next = argv[i + 1];
      if (next === undefined || next.startsWith("--")) throw new Error(`${arg} needs a value`);
      i += 1;
      return next;
    };
    if (arg === "--port") out.port = Number(value());
    else if (arg === "--bind") out.bind = value();
    else if (arg === "--timeout-s") out.timeoutS = Number(value());
    else if (arg === "--claude-bin") out.claudeBin = value();
    else if (arg === "--model-triage") out.models.triage = checkModelAlias(value());
    else if (arg === "--model-score") out.models.score = checkModelAlias(value());
    else if (arg === "--model-tailor") out.models.tailor = checkModelAlias(value());
    else if (arg === "--help" || arg === "-h") out.help = true;
    else throw new Error(`unknown argument ${arg}`);
  }
  if (!Number.isInteger(out.port) || out.port < 0 || out.port > 65535) throw new Error("--port must be 0 to 65535");
  if (!Number.isInteger(out.timeoutS) || out.timeoutS < 10 || out.timeoutS > LIMITS.maxTimeoutS) throw new Error(`--timeout-s must be 10 to ${LIMITS.maxTimeoutS}`);
  if (!["127.0.0.1", "::1"].includes(out.bind) && !isPrivateIpv4(out.bind)) throw new Error("--bind must be 127.0.0.1, ::1 or a private IPv4 address");
  return out;
}

async function main() {
  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`${error.message}\n${USAGE}\n`);
    return 2;
  }
  if (args.help) {
    process.stdout.write(`${USAGE}\n`);
    return 0;
  }
  const config = {
    command: { file: args.claudeBin, prefixArgs: [] },
    models: args.models,
    timeoutMs: args.timeoutS * 1000,
    parentEnv: process.env,
  };
  const version = await checkCliVersion(config);
  if (!version.ok) {
    process.stderr.write(`${version.reason}\n`);
    return 3;
  }
  config.cliVersion = version.version;
  if (version.version !== VERIFIED_CLI_VERSION) process.stderr.write(`note: tested on claude ${VERIFIED_CLI_VERSION}, found ${version.version}.\n`);
  const token = `jhpcb_${randomBytes(32).toString("base64url")}`;
  let boundPort = args.port;
  const server = createBridge({
    token,
    config,
    port: () => boundPort,
    extraHosts: args.bind === "127.0.0.1" || args.bind === "::1" ? [] : [args.bind],
    log: (line) => process.stderr.write(`${line}\n`),
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(args.port, args.bind, resolve);
  }).catch((error) => {
    process.stderr.write(`could not listen on ${args.bind}:${args.port}: ${error.code ?? "error"}. Pick another --port.\n`);
    return Promise.reject(error);
  });
  boundPort = server.address().port;
  process.stdout.write(`${WARNING}\n\nBridge listening on http://${args.bind}:${boundPort}\nToken (shown once, paste it into the app): ${token}\n`);
  const stop = () => server.close(() => process.exit(0));
  process.on("SIGINT", stop);
  process.on("SIGTERM", stop);
  return null;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  main().then(
    (code) => {
      if (code !== null) process.exit(code);
    },
    () => process.exit(1),
  );
}
