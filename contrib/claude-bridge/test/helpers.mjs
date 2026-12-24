import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createBridge } from "../src/server.js";
import { DEFAULT_MODELS } from "../src/limits.js";

export const TOKEN = "jhpcb_test-token-not-a-secret-0123456789abcdefghijklmnopqrs";
const FAKE = new URL("./fake-claude.mjs", import.meta.url);

/** A fake CLI in its own temp dir, plus the config the bridge needs to run it. */
export function makeFake(parentEnv = { PATH: process.env.PATH }) {
  const dir = mkdtempSync(join(tmpdir(), "jhp-fake-claude-"));
  const script = join(dir, "fake-claude.mjs");
  copyFileSync(FAKE, script);
  const config = {
    command: { file: process.execPath, prefixArgs: [script] },
    models: { ...DEFAULT_MODELS },
    timeoutMs: 20_000,
    parentEnv,
    cliVersion: "2.1.357",
  };
  return {
    dir,
    config,
    lastCall: () => JSON.parse(readFileSync(join(dir, "last-call.json"), "utf8")),
    hasCall: () => existsSync(join(dir, "last-call.json")),
    runs: () => (existsSync(join(dir, "calls.log")) ? readFileSync(join(dir, "calls.log"), "utf8").split("\n").filter(Boolean).length : 0),
    reset: () => rmSync(join(dir, "last-call.json"), { force: true }),
    logOut: () => writeFileSync(join(dir, "logged-out"), ""),
    grandchildPid: () => Number(readFileSync(join(dir, "grandchild.pid"), "utf8")),
    cleanup: () => rmSync(dir, { recursive: true, force: true }),
  };
}

export async function startBridge(config, options = {}) {
  const logs = [];
  let port = 0;
  const server = createBridge({ token: TOKEN, config, port: () => port, log: (line) => logs.push(line), ...options });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  port = server.address().port;
  return { port, logs, server, close: () => new Promise((resolve) => { server.closeAllConnections(); server.close(resolve); }) };
}

/** Raw HTTP so tests can set any Host or Origin header. */
export function request(port, { method = "POST", path = "/v1/complete", headers = {}, body, token = TOKEN, json = true } = {}) {
  const payload = body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body);
  const allHeaders = {
    host: `127.0.0.1:${port}`,
    ...(token === null ? {} : { authorization: `Bearer ${token}` }),
    ...(payload !== undefined && json ? { "content-type": "application/json" } : {}),
    ...(payload !== undefined ? { "content-length": String(Buffer.byteLength(payload)) } : {}),
    ...headers,
  };
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port, method, path, headers: allHeaders }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        const text = Buffer.concat(chunks).toString("utf8");
        let data = null;
        try { data = JSON.parse(text); } catch { /* not json */ }
        resolve({ status: res.statusCode, data, text });
      });
    });
    req.on("error", reject);
    req.end(payload);
  });
}

export const body = (user, extra = {}) => ({ user, model_tier: "triage", ...extra });
export const SCHEMA = { type: "object", properties: { verdict: { type: "string" } }, required: ["verdict"] };
export { mkdirSync };
