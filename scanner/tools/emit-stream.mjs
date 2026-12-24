// Emits a contract NDJSON scan stream from in-memory fake providers (no network). Used by the Python
// conformance test (backend/tests/sources/test_node_stream_conformance.py), which parses every line
// with the pydantic models in backend/contracts.
import { scope } from "../lib/scope.mjs";
import { runScan, validateScanRequest } from "../lib/scan.mjs";

const big = "Zürich → Dubai 日本語 😀 ".repeat(40000); // far over every cap, non-ASCII
const jobs = [
  {
    title: "Machine Learning Engineer", url: "https://jobs.example.com/acme/openings/1042", company: "Acme Example Ltd",
    location: "Dubai, United Arab Emirates", locations: ["Dubai"], country: "AE", workplaceType: "hybrid", postedAt: Date.now() - 3600_000,
    description: big, descriptionHtml: `<p>${big}</p><script>x()</script>`,
    salary: { min: 1, max: 2, currency: "AED", period: "year", posted: { min: 25000, max: 32000 } },
    listingIdentity: { ats_provider: "greenhouse", board_slug: "acme-example", posting_id: "1042" }, requisitionId: "REQ-1042", language: "en",
  },
  {
    title: "Founding AI Engineer", url: "https://yc.example.org/companies/example-labs/jobs/a1b2c3", company: "Example Labs",
    location: "Remote (US or Canada)", locationPolicy: "remote-region", description: "line\u2028break\u0085 and \u0000 control",
  },
  { title: "Data Engineer\u2029", url: "https://jobs.example.com/acme/openings/1043", company: "Acme Example Ltd", location: "Dubai" },
];
const providers = new Map([
  ["ok", { id: "ok", async fetch() { scope.getStore().onHit({ host: "jobs.example.com", status: "200", bytes: 48211 }); return jobs; } }],
  ["limited", { id: "limited", async fetch() { throw Object.assign(new Error("HTTP 429"), { status: 429 }); } }],
]);
const request = validateScanRequest({
  scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11",
  since_days: 3,
  sources: [
    { source_id: 7, provider: "ok", entry: { name: "Acme Example Ltd" } },
    { source_id: 9, provider: "limited", entry: {} },
    { source_id: 11, provider: "missing", entry: {} },
  ],
});
// A transport stand-in with no network and no dependencies (the Python CI job does not run `npm ci`).
const transport = {
  makeContext: () => ({ fetchRaw: async () => ({ status: 404, headers: new Headers(), text: "", bytes: 0 }) }),
  withScope: (store, fn) => scope.run(store, fn),
};
await runScan(request, { transport, providers, emit: (line) => { process.stdout.write(line); } });
