// Runs a vendored provider against saved (trimmed, fictional) fixtures with no network.
// The context routes every request by URL (regexp) to a fixture; an unrouted URL fails the test
// loudly, so a provider that starts calling an unexpected endpoint cannot pass silently.
import { loadProviders } from "../../vendor/providers/_registry.mjs";
import { fileURLToPath } from "node:url";
import { scope } from "../../lib/scope.mjs";
import { toScannerJob } from "../../lib/map-job.mjs";
import { validateDef } from "./schema.mjs";

let registry;
export async function providers() {
  registry ??= await loadProviders(fileURLToPath(new URL("../../vendor/providers/", import.meta.url)));
  return registry;
}

/** @param {[RegExp | string, any][]} routes */
export function routedContext(routes, calls = []) {
  const find = (url, method) => {
    for (const [pattern, payload] of routes) {
      const hit = pattern instanceof RegExp ? pattern.test(`${method} ${url}`) : `${method} ${url}`.includes(pattern);
      if (hit) return payload;
    }
    throw new Error(`no fixture for ${method} ${url}`);
  };
  const respond = (url, opts = {}) => {
    calls.push({ url, method: opts.method ?? "GET", body: opts.body ?? null, redirect: opts.redirect, tlsMinVersion: opts.tlsMinVersion });
    const payload = find(url, opts.method ?? "GET");
    if (payload instanceof Error) throw payload;
    return typeof payload === "function" ? payload(url, opts) : payload;
  };
  return {
    transport: "http",
    async fetchJson(url, opts) { const r = await respond(url, opts); return typeof r === "string" ? JSON.parse(r) : structuredClone(r); },
    async fetchText(url, opts) { const r = await respond(url, opts); return typeof r === "string" ? r : JSON.stringify(r); },
    async fetchResponse(url, opts) { const r = await respond(url, opts); return new Response(typeof r === "string" ? r : JSON.stringify(r), { status: 200 }); },
    async sleep() {},
    calls,
  };
}

/**
 * Run provider `id` and map every job to the contract. Returns {raw, jobs}.
 * `robots` defaults to allow-all so config-driven providers can run offline.
 */
export async function runProvider(id, entry, routes, { maxPages, robots = async () => ({ allowed: true, code: "robots_allowed", reason: "" }) } = {}) {
  const provider = (await providers()).get(id);
  if (!provider) throw new Error(`provider ${id} is not loaded`);
  const calls = [];
  const ctx = routedContext(routes, calls);
  if (maxPages) ctx.maxPages = maxPages;
  const raw = await scope.run({ robots }, () => provider.fetch({ provider: id, ...entry }, ctx));
  const jobs = raw.map((r) => toScannerJob(r, entry)).filter((m) => m.job).map((m) => m.job);
  for (const j of jobs) {
    const errors = validateDef("ScannerJob", j);
    if (errors.length) throw new Error(`${id}: job violates the contract: ${errors.join("; ")}`);
  }
  return { raw, jobs, calls };
}
