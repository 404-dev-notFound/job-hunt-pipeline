#!/usr/bin/env node
// Derived in part from ai-job-search (c) Mads Lorentzen, MIT. Off by default; see README.md for the warning.
import { homedir } from "node:os";
import { join } from "node:path";
import { appBase } from "./ingest.js";
import { EXIT, LIMITS, WARNING, run } from "./run.js";

const USAGE = `usage: node src/cli.js --location "<place>" --query "<keywords>" [--query ...] [--jobage <days>] [--remote remote|hybrid|onsite]
                       --i-accept-the-risk
env:   JHP_INGEST_TOKEN  contrib ingest token from your app (Settings, Sources)
       JHP_APP_URL       default http://127.0.0.1:8765 (loopback only)
limits: ${LIMITS.maxQueries} queries, ${LIMITS.maxPagesPerQuery} pages per query, ${LIMITS.maxDetailsPerRun} details per run, 2 runs per day, 8-15 s between requests.`;

/**
 * Node only honours HTTP_PROXY when NODE_USE_ENV_PROXY=1. If that is on, the ingest POST to your own app (which
 * carries the bearer token) would go through the proxy unless loopback is excluded. Returns a message or null.
 */
export function proxyProblem(env) {
  const on = ["1", "true"].includes(String(env.NODE_USE_ENV_PROXY ?? "").toLowerCase());
  const proxied = ["HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"].some((name) => env[name]);
  const noProxy = String(env.NO_PROXY ?? env.no_proxy ?? "");
  if (on && proxied && !/(^|,)\s*(127\.0\.0\.1|localhost|\*)\s*(,|$)/.test(noProxy)) {
    return "NODE_USE_ENV_PROXY is on and a proxy is set: your ingest token would travel through that proxy. Set NO_PROXY=127.0.0.1,localhost or unset the proxy.";
  }
  return null;
}

export function parseArgs(argv) {
  const out = { queries: [], accepted: false };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    const value = () => {
      const next = argv[i + 1];
      if (next === undefined || next.startsWith("--")) throw new Error(`${arg} needs a value`);
      i += 1;
      return next;
    };
    if (arg === "--query" || arg === "-q") out.queries.push(value());
    else if (arg === "--location" || arg === "-l") out.location = value();
    else if (arg === "--jobage") out.jobage = Number(value());
    else if (arg === "--remote") out.remote = value();
    else if (arg === "--state") out.state = value();
    else if (arg === "--i-accept-the-risk") out.accepted = true;
    else if (arg === "--help" || arg === "-h") out.help = true;
    else throw new Error(`unknown argument ${arg}`);
  }
  if (out.jobage !== undefined && (!Number.isInteger(out.jobage) || out.jobage < 1)) throw new Error("--jobage must be a whole number of days");
  if (out.remote !== undefined && !["remote", "hybrid", "onsite"].includes(out.remote)) throw new Error("--remote must be remote, hybrid or onsite");
  return out;
}

async function main() {
  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`${error.message}\n${USAGE}\n`);
    return EXIT.REFUSED;
  }
  if (args.help) {
    process.stdout.write(`${WARNING}\n\n${USAGE}\n`);
    return EXIT.OK;
  }
  process.stderr.write(`${WARNING}\n\n`);
  const proxy = proxyProblem(process.env);
  if (proxy) {
    process.stderr.write(`${proxy}\n`);
    return EXIT.REFUSED;
  }
  const result = await run({
    ...args,
    token: process.env.JHP_INGEST_TOKEN ?? "",
    appBase: appBase(process.env.JHP_APP_URL || undefined),
    statePath: args.state ?? join(homedir(), ".jhp-linkedin-guest-state.json"),
  }, { log: (message) => process.stderr.write(`${message}\n`) });
  process.stderr.write(`${result.message}\n`);
  process.stdout.write(`${JSON.stringify({ requests: result.requests, posted: result.posted, duplicates: result.duplicates, rejected: result.rejected, wall: result.wall })}\n`);
  return result.exit;
}

if (process.argv[1] && process.argv[1].endsWith("cli.js")) {
  process.exitCode = await main();
}
