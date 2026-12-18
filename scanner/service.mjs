// Scanner sidecar (WP0 stub; WP2 implements contract A5 with the vendored providers).
// Node 22, no dependencies. Listens on the internal `core` network only.
// Every /v1/* route requires the X-Scanner-Token header (constant-time compare)
// and answers 501 until WP2 lands; /healthz needs no token.
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { timingSafeEqual } from "node:crypto";
import { pathToFileURL } from "node:url";

export const VERSION = "0.1.0";
const TOKEN_PATTERN = /^[0-9a-f]{64}$/;

export function loadToken(path) {
  const token = readFileSync(path, "utf8").trim();
  if (!TOKEN_PATTERN.test(token)) {
    throw new Error("scanner token file is malformed");
  }
  return Buffer.from(token, "utf8");
}

export function tokenMatches(expected, presented) {
  if (typeof presented !== "string") return false;
  const given = Buffer.from(presented, "utf8");
  return given.length === expected.length && timingSafeEqual(given, expected);
}

function send(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json",
    "content-length": Buffer.byteLength(payload),
    "cache-control": "no-store",
  });
  res.end(payload);
}

export function createScanner(token) {
  return createServer((req, res) => {
    const path = new URL(req.url ?? "/", "http://scanner.invalid").pathname;
    if (req.method === "GET" && path === "/healthz") {
      send(res, 200, { status: "ok", version: VERSION });
      return;
    }
    if (!path.startsWith("/v1/")) {
      send(res, 404, { error: "not_found" });
      return;
    }
    if (!tokenMatches(token, req.headers["x-scanner-token"])) {
      send(res, 401, { error: "unauthorized" });
      return;
    }
    send(res, 501, { error: "not_implemented" });
  });
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  const token = loadToken(process.env.JHP_SCANNER_TOKEN_FILE ?? "/run/jhp-secrets/scanner.token");
  const port = Number(process.env.JHP_SCANNER_PORT ?? 8080);
  const server = createScanner(token);
  server.listen(port, "0.0.0.0");
  const shutdown = () => server.close(() => process.exit(0));
  process.on("SIGTERM", shutdown);
  process.on("SIGINT", shutdown);
}
