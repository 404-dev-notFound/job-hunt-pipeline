// Worker for test/provider-matrix.test.mjs: runs one provider's fetch() against a canned response in which ONE string
// field (or the raw text body) is replaced by a hostile shape, then maps the jobs to the contract. It runs in a worker
// thread so a regex that never returns can be killed by the parent instead of hanging the test run.
import { parentPort } from "node:worker_threads";
import { providers, routedContext } from "./provider-harness.mjs";
import * as fx from "../fixtures/providers.mjs";
import { toScannerJob } from "../../lib/map-job.mjs";
import { scope } from "../../lib/scope.mjs";

const rep = (u, n) => u.repeat(Math.ceil(n / u.length)).slice(0, n);
export const SHAPES = {
  comment: (n) => rep("<!--", n), cdata: (n) => rep("<![CDATA[", n), scriptOpen: (n) => rep("<script", n), scriptTag: (n) => rep("<script>", n),
  anchorSp: (n) => rep("<a ", n), openQuote: (n) => rep('<a href="', n), lt: (n) => rep("<", n), ltsp: (n) => rep("< ", n), utag: (n) => rep("</", n),
  entDec: (n) => rep("&#", n), item: (n) => rep("<item>", n), itemsp: (n) => rep("<item ", n), entry: (n) => rep("<entry>", n), link: (n) => rep("<link ", n),
  spaces: (n) => `${rep(" ", n)}x`, commas: (n) => rep("a, ", n), onattr: (n) => `<b${rep(" onx=", n)}>`, idot: (n) => rep("\u0130", n),
};

const fxAll = { ...fx.SIMPLE, ...fx.HEAVY, ...fx.CONFIG_DRIVEN };
const registry = await providers();
const isJson = (p) => { if (typeof p !== "string") return p; try { return JSON.parse(p); } catch { return undefined; } };

function substitute(node, key, bad, inArrayOf) {
  if (Array.isArray(node)) return node.map((v) => (typeof v === "string" ? (inArrayOf === key ? bad : v) : substitute(v, key, bad, inArrayOf)));
  if (node && typeof node === "object") {
    return Object.fromEntries(Object.entries(node).map(([k, v]) => [k, typeof v === "string" ? (k === key ? bad : v) : substitute(v, key, bad, Array.isArray(v) && k === key ? key : undefined)]));
  }
  return node;
}

function stringKeys(node, out = new Set()) {
  if (Array.isArray(node)) node.forEach((v) => stringKeys(v, out));
  else if (node && typeof node === "object") for (const [k, v] of Object.entries(node)) { if (typeof v === "string" || (Array.isArray(v) && typeof v[0] === "string")) out.add(k); stringKeys(v, out); }
  return out;
}

async function run(id, key, bad) {
  const c = fxAll[id];
  const routes = c.routes.map(([re, payload]) => [re, (u, o) => {
    const value = typeof payload === "function" ? payload(u, o) : payload;
    if (value instanceof Error) throw value;
    const parsed = isJson(value);
    if (parsed === undefined) return key === "#text" ? bad : value; // a text/xml/html body
    return substitute(parsed, key, bad);
  }]);
  const ctx = routedContext(routes);
  ctx.maxPages = 1;
  try {
    const jobs = await scope.run({ robots: async () => ({ allowed: true, code: "ok", reason: "" }) }, () => registry.get(id).fetch({ name: "Acme", provider: id, ...c.entry }, ctx));
    for (const j of jobs) toScannerJob(j, {});
    return jobs.length;
  } catch (e) {
    return `E:${String(e.message).slice(0, 40)}`;
  }
}

parentPort.on("message", async (m) => {
  if (m.list) {
    const keys = {};
    for (const id of Object.keys(fxAll)) {
      const seen = new Set(["#text"]);
      for (const [, payload] of fxAll[id].routes) { const p = typeof payload === "function" ? undefined : isJson(payload); if (p !== undefined) stringKeys(p, seen); }
      keys[id] = [...seen];
    }
    return parentPort.postMessage({ ids: [...registry.keys()], keys, shapes: Object.keys(SHAPES) });
  }
  const { BLOCK_SHAPES } = await import("../fixtures/block-shapes.mjs");
  const bad = m.block !== undefined ? BLOCK_SHAPES[m.id][m.block].make(m.n) : SHAPES[m.shape](m.n);
  const t0 = performance.now();
  const result = await run(m.id, m.block !== undefined ? BLOCK_SHAPES[m.id][m.block].key : m.key, bad);
  return parentPort.postMessage({ ms: performance.now() - t0, result });
});
