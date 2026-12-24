// The HTTP face of the bridge: loopback only, one bearer token, no CORS, no cookies, no logging of bodies.
import { createHash, timingSafeEqual } from "node:crypto";
import http from "node:http";
import { loginStatus } from "./info.js";
import { LIMITS } from "./limits.js";
import { MESSAGES } from "./parse.js";
import { AbortedError, QueueFullError, SerialQueue } from "./queue.js";
import { runClaude } from "./runner.js";
import { validateCompleteRequest } from "./validate.js";

const FIXED_HOSTS = ["127.0.0.1", "localhost", "[::1]", "host.docker.internal"];
const STATUS_FOR_KIND = { rate_limited: 429, not_logged_in: 502, timeout: 504, bad_output: 502, bridge_error: 502 };

const digest = (value) => createHash("sha256").update(value, "utf8").digest();

/** True when `presented` equals `expected`. Both are hashed first, so the comparison length never leaks the token length. */
export function tokensMatch(presented, expected) {
  return timingSafeEqual(digest(String(presented)), digest(String(expected)));
}

/** Host header allow-list: loopback names and host.docker.internal (what a container uses), on OUR port only. */
export function hostAllowed(header, port, extraHosts = []) {
  if (typeof header !== "string") return false;
  const lower = header.toLowerCase();
  return [...FIXED_HOSTS, ...extraHosts].some((name) => lower === `${name}:${port}`);
}

function send(res, status, body) {
  const text = JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(text),
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
  });
  res.end(text);
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    const declared = Number(req.headers["content-length"]);
    if (Number.isFinite(declared) && declared > limit) return reject(Object.assign(new Error("too large"), { status: 413 }));
    const chunks = [];
    let size = 0;
    req.on("data", (chunk) => {
      size += chunk.length;
      if (size > limit) {
        chunks.length = 0;
        req.destroy();
        reject(Object.assign(new Error("too large"), { status: 413 }));
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", () => reject(Object.assign(new Error("read failed"), { status: 400 })));
  });
}

/**
 * @param {{ token: string, port: () => number, config: object, log?: (line: string) => void, extraHosts?: string[], run?: Function }} options
 */
export function createBridge({ token, port, config, log = () => {}, extraHosts = [], run = runClaude }) {
  const queue = new SerialQueue(LIMITS.maxQueued);

  const guard = (req) => {
    if (!hostAllowed(req.headers.host, port(), extraHosts)) return [421, "unknown_host"];
    if (req.headers.origin !== undefined || req.headers["sec-fetch-site"] !== undefined) return [403, "browser_request"];
    const auth = req.headers.authorization;
    if (typeof auth !== "string" || !auth.startsWith("Bearer ") || !tokensMatch(auth.slice(7), token)) return [401, "unauthorized"];
    return null;
  };

  const complete = async (req, res) => {
    if (!/^application\/json\s*(;|$)/i.test(req.headers["content-type"] ?? "")) return [415, "unsupported_media_type"];
    let parsed;
    try {
      parsed = JSON.parse(await readBody(req, LIMITS.maxRequestBytes));
    } catch (error) {
      return [error.status ?? 400, error.status === 413 ? "too_large" : "bad_json"];
    }
    const checked = validateCompleteRequest(parsed);
    if (!checked.ok) {
      send(res, 400, { ok: false, error_kind: "bad_request", message: checked.message });
      return [400, "bad_request"];
    }
    // A caller that hangs up must not leave work behind: a queued job is dropped, a running claude is killed.
    const gone = new AbortController();
    res.on("close", () => {
      if (!res.writableFinished) gone.abort();
    });
    let answer;
    try {
      answer = await queue.run(() => run(checked.value, config, gone.signal), gone.signal);
    } catch (error) {
      if (error instanceof AbortedError) return [499, "client_closed"];
      if (!(error instanceof QueueFullError)) throw error;
      send(res, 503, { ok: false, error_kind: "busy", message: "The bridge is handling other requests. Try again shortly." });
      return [503, "busy"];
    }
    if (gone.signal.aborted) return [499, "client_closed"];
    const status = answer.ok ? 200 : (STATUS_FOR_KIND[answer.error_kind] ?? 502);
    send(res, status, answer);
    return [status, answer.ok ? "ok" : answer.error_kind];
  };

  const status = async (res) => {
    const login = await queue.run(() => loginStatus(config));
    send(res, 200, { ok: true, bridge: "jhp-claude-bridge", version: config.cliVersion ?? null, ...login });
    return [200, "ok"];
  };

  const server = http.createServer(async (req, res) => {
    const started = Date.now();
    let outcome = [500, "internal"];
    try {
      const url = new URL(req.url ?? "/", "http://bridge.invalid");
      const refused = guard(req);
      if (refused) outcome = refused;
      else if (req.method === "POST" && url.pathname === "/v1/complete") outcome = await complete(req, res);
      else if (req.method === "GET" && url.pathname === "/v1/status") outcome = await status(res);
      else outcome = [url.pathname === "/v1/complete" || url.pathname === "/v1/status" ? 405 : 404, "not_found"];
      if (!res.headersSent && !res.destroyed) send(res, outcome[0], { ok: false, error_kind: outcome[1], message: MESSAGES[outcome[1]] ?? outcome[1] });
    } catch (error) {
      outcome = error instanceof QueueFullError ? [503, "busy"] : [500, "internal"];
      if (!res.headersSent) send(res, outcome[0], { ok: false, error_kind: outcome[1], message: outcome[1] });
    } finally {
      // Counts, durations and error kinds only. Never a body, a header, a path with query, or a token.
      log(`${new Date().toISOString()} ${req.method} ${(req.url ?? "").split("?")[0].slice(0, 40)} ${outcome[0]} ${outcome[1]} ${Date.now() - started}ms`);
    }
  });
  server.headersTimeout = 10_000;
  server.requestTimeout = 30_000;
  server.keepAliveTimeout = 2_000;
  server.maxRequestsPerSocket = 20;
  return server;
}
