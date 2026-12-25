// Scanner sidecar: contract A5 HTTP surface (backend/contracts/scanner.schema.json).
//
// Node 22, on the internal `core` network only. It has no database access and holds one secret:
// the scanner token, read from a single mounted file. Every /v1/* route requires the
// X-Scanner-Token header (constant-time compare, checked BEFORE the body is read); /healthz needs
// no token. All outbound traffic goes through lib/transport.mjs (SSRF guard, caps, robots, pacing).
//
//   GET  /healthz
//   GET  /v1/providers      -> [{id, version}]
//   POST /v1/scan           -> application/x-ndjson (job | net | source_result | summary lines)
//   POST /v1/fetch-posting  -> {job, fetch_meta}
//   POST /v1/liveness       -> {items, hosts}
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { timingSafeEqual } from "node:crypto";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createTransport } from "./lib/transport.mjs";
import { runScan, validateScanRequest, RequestError } from "./lib/scan.mjs";
import { fetchPosting, FetchPostingError } from "./lib/fetch-posting.mjs";
import { checkLiveness, validateLivenessRequest } from "./lib/liveness.mjs";
import { BoundedPolicyCache } from "./lib/robots.mjs";
import { loadProviders } from "./vendor/providers/_registry.mjs";

export const VERSION = "0.1.0";
const TOKEN_PATTERN = /^[0-9a-f]{64}$/;
const MAX_BODY = { "/v1/scan": 4 * 1024 * 1024, "/v1/fetch-posting": 8 * 1024, "/v1/liveness": 256 * 1024 };
const MAX_ACTIVE = 4;
const BODY_DEADLINE_MS = 15_000;
const PROVIDERS_DIR = fileURLToPath(new URL("./vendor/providers/", import.meta.url));

export function loadToken(path) {
  const token = readFileSync(path, "utf8").trim();
  if (!TOKEN_PATTERN.test(token)) throw new Error("scanner token file is malformed");
  return Buffer.from(token, "utf8");
}

export function tokenMatches(expected, presented) {
  if (typeof presented !== "string") return false;
  const given = Buffer.from(presented, "utf8");
  return given.length === expected.length && timingSafeEqual(given, expected);
}

function send(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(payload), "cache-control": "no-store", "x-content-type-options": "nosniff" });
  res.end(payload);
}

/**
 * Write lines to a response with back-pressure: resolves when the client has caught up or is gone. Sources write
 * concurrently, so all of them share ONE pair of listeners while the client is behind.
 */
export function lineWriter(res) {
  let caughtUp = null;
  return (line) => {
    if (res.write(line) || res.destroyed) return undefined;
    caughtUp ??= new Promise((resolve) => {
      const done = () => {
        res.off("drain", done);
        res.off("close", done);
        caughtUp = null;
        resolve();
      };
      res.on("drain", done);
      res.on("close", done);
    });
    return caughtUp;
  };
}

/** Read a JSON body under a byte cap and a total deadline. Rejects with {status, error}. */
function readJson(req, max, deadlineMs) {
  return new Promise((resolve, reject) => {
    const type = String(req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase();
    if (type !== "application/json") return reject({ status: 415, error: "content_type_must_be_json" });
    const declared = Number(req.headers["content-length"]);
    if (Number.isFinite(declared) && declared > max) return reject({ status: 413, error: "body_too_large" });
    const chunks = [];
    let total = 0;
    let settled = false;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      fn(value);
    };
    // A slow or stalled body must not hold one of the few request slots: give up after the deadline.
    const timer = setTimeout(() => { finish(reject, { status: 408, error: "body_timeout" }); }, deadlineMs);
    req.on("data", (c) => {
      total += c.length;
      if (total > max) finish(reject, { status: 413, error: "body_too_large" }); else if (!settled) chunks.push(c);
    });
    req.on("end", () => {
      try { finish(resolve, JSON.parse(Buffer.concat(chunks).toString("utf8"))); } catch { finish(reject, { status: 400, error: "invalid_json" }); }
    });
    req.on("error", () => finish(reject, { status: 400, error: "read_error" }));
  });
}

/**
 * @param {Buffer} token
 * @param {{ transport?: any, providers?: Map<string, any>, log?: (m: string) => void }} [options]
 */
export function createScanner(token, options = {}) {
  const transport = options.transport ?? createTransport();
  let providersPromise = options.providers ? Promise.resolve(options.providers) : null;
  const getProviders = () => (providersPromise ??= loadProviders(PROVIDERS_DIR));
  const log = options.log ?? (() => {});
  const bodyDeadlineMs = options.bodyDeadlineMs ?? BODY_DEADLINE_MS;
  const robotsCache = new BoundedPolicyCache(); // one robots.txt request per host, however many postings are fetched there
  let active = 0;

  const server = createServer(async (req, res) => {
    const path = new URL(req.url ?? "/", "http://scanner.invalid").pathname;
    if (req.method === "GET" && path === "/healthz") return send(res, 200, { status: "ok", version: VERSION });
    if (!path.startsWith("/v1/")) return send(res, 404, { error: "not_found" });
    if (!tokenMatches(token, req.headers["x-scanner-token"])) return send(res, 401, { error: "unauthorized" });

    if (path === "/v1/providers") {
      if (req.method !== "GET") return send(res, 405, { error: "method_not_allowed" });
      const providers = await getProviders();
      return send(res, 200, [...providers.keys()].sort().map((id) => ({ id, version: VERSION })));
    }
    if (!(path in MAX_BODY)) return send(res, 404, { error: "not_found" });
    if (req.method !== "POST") return send(res, 405, { error: "method_not_allowed" });
    if (active >= MAX_ACTIVE) return send(res, 503, { error: "busy" });
    active++;
    try {
      const body = await readJson(req, MAX_BODY[path], bodyDeadlineMs);
      if (path === "/v1/scan") return await handleScan(res, body);
      if (path === "/v1/fetch-posting") return await handleFetch(res, body);
      return await handleLiveness(res, body);
    } catch (err) {
      if (err && Number.isInteger(err.status) && typeof err.error === "string") {
        // The client may still be sending: answer, then drop the connection instead of reading the rest.
        if (err.status === 408 || err.status === 413) {
          res.setHeader("connection", "close");
          res.once("finish", () => req.destroy());
        }
        return send(res, err.status, { error: err.error });
      }
      log(`unhandled ${path}: ${err?.code ?? err?.name ?? "error"}`);
      if (!res.headersSent) return send(res, 500, { error: "internal_error" });
      res.destroy();
    } finally {
      active--;
    }
  });
  server.requestTimeout = 0; // scans stream for up to budget_s; per-route limits apply instead
  server.headersTimeout = 15_000;
  server.maxHeadersCount = 50;
  server.keepAliveTimeout = 5_000;

  async function handleScan(res, body) {
    let request;
    try { request = validateScanRequest(body); } catch (e) {
      if (e instanceof RequestError) return send(res, 422, { error: "invalid_request", detail: e.message });
      throw e;
    }
    const providers = await getProviders();
    const ac = new AbortController();
    res.on("close", () => { if (!res.writableEnded) ac.abort(); });
    res.writeHead(200, { "content-type": "application/x-ndjson", "cache-control": "no-store", "x-content-type-options": "nosniff" });
    const emit = lineWriter(res);
    await runScan(request, { transport, providers, emit, signal: ac.signal, log });
    res.end();
  }

  async function handleFetch(res, body) {
    if (!body || typeof body !== "object" || Array.isArray(body) || Object.keys(body).some((k) => k !== "url") || typeof body.url !== "string") {
      return send(res, 422, { error: "invalid_request" });
    }
    try {
      return send(res, 200, await fetchPosting(body.url, { transport, robotsCache }));
    } catch (err) {
      if (err instanceof FetchPostingError) return send(res, err.status, { error: err.code, ...err.extra });
      throw err;
    }
  }

  async function handleLiveness(res, body) {
    let request;
    try { request = validateLivenessRequest(body); } catch (e) { return send(res, 422, { error: "invalid_request", detail: String(e.message) }); }
    return send(res, 200, await checkLiveness(request, { transport }));
  }

  server.on("close", () => { transport.close?.(); });
  return server;
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  const token = loadToken(process.env.JHP_SCANNER_TOKEN_FILE ?? "/run/jhp-secrets/scanner.token");
  const port = Number(process.env.JHP_SCANNER_PORT ?? 8080);
  const server = createScanner(token, { log: (m) => console.error(m) });
  server.listen(port, "0.0.0.0");
  const shutdown = () => server.close(() => process.exit(0));
  process.on("SIGTERM", shutdown);
  process.on("SIGINT", shutdown);
}
