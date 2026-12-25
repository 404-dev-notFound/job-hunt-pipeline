// Fake scanner sidecar for the end-to-end run. HARNESS ONLY: mounted over the scanner service by compose.e2e.yaml.
// Same token rule as the real one (X-Scanner-Token from JHP_SCANNER_TOKEN_FILE); it fetches nothing from the internet and
// answers with the contract fixtures (/fixtures is backend/contracts/fixtures, mounted read-only).
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";

const token = readFileSync(process.env.JHP_SCANNER_TOKEN_FILE ?? "/run/jhp-secrets/scanner.token", "utf8").trim();
const fixtureDir = process.env.JHP_FIXTURES_DIR ?? "/fixtures";
const fixture = (name) => readFileSync(`${fixtureDir}/${name}`, "utf8");
const stream = fixture("scanner_stream.ndjson").trim().split("\n");

function tokenOk(given) {
  const a = Buffer.from(token);
  const b = Buffer.from(typeof given === "string" ? given : "");
  return a.length === b.length && timingSafeEqual(a, b);
}

function readBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
  });
}

const json = (res, status, body) => {
  const payload = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(payload) });
  res.end(payload);
};

createServer(async (req, res) => {
  const path = new URL(req.url ?? "/", "http://scanner.invalid").pathname;
  if (req.method === "GET" && path === "/healthz") return json(res, 200, { status: "ok", version: "e2e-fake" });
  if (!tokenOk(req.headers["x-scanner-token"])) return json(res, 401, { error: "unauthorized" });
  const body = await readBody(req);
  if (path === "/v1/scan") {
    // One healthy source: the fixture's first job, its result line, then the summary; nothing else.
    const job = stream.find((l) => /"type": "job"/.test(l));
    const sourceId = JSON.parse(job).source_id;
    const result = JSON.stringify({ type: "source_result", source_id: sourceId, status: "reachable", count: 1, elapsed_ms: 5 });
    const lines = [job, result, stream.at(-1)];
    res.writeHead(200, { "content-type": "application/x-ndjson" });
    return res.end(lines.join("\n") + "\n");
  }
  if (path === "/v1/fetch-posting") {
    const response = JSON.parse(fixture("fetch_posting_response.json"));
    // The contract fixture's text is one line; the app does not judge a job on a text that short.
    response.job.descriptionText += " You will own data pipelines, model evaluation and monitoring with a small product team.".repeat(6);
    try {
      const url = JSON.parse(body).url;
      if (typeof url === "string") response.job.url = url;
    } catch {
      // a malformed body keeps the fixture URL
    }
    return json(res, 200, response);
  }
  if (path === "/v1/liveness") return json(res, 200, JSON.parse(fixture("liveness_response.json")));
  return json(res, 404, { error: "not_found" });
}).listen(Number(process.env.JHP_SCANNER_PORT ?? 8080), "0.0.0.0");
