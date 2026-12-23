// A strict real transport (URL policy, scope) whose network exchange is replaced by canned routes.
// routes: { "https://host/path": {status, headers?, text?} | Error }.
import { createTransport } from "../../lib/transport.mjs";
import { scope } from "../../lib/scope.mjs";

export function fakeTransport(routes, calls = []) {
  const real = createTransport({ minIntervalMs: 0 });
  async function exchange(rawUrl, opts = {}) {
    const url = real.checkUrl(rawUrl).href;
    calls.push(url);
    const r = routes[url];
    const host = new URL(url).hostname;
    if (r instanceof Error) { scope.getStore()?.onHit?.({ host, status: "error", bytes: 0 }); throw r; }
    if (!r) { scope.getStore()?.onHit?.({ host, status: "404", bytes: 0 }); return { status: 404, statusText: "", headers: new Headers(), text: "", bytes: 0, finalUrl: url }; }
    const text = r.text ?? "";
    scope.getStore()?.onHit?.({ host, status: String(r.status), bytes: Buffer.byteLength(text) });
    if (r.status >= 300 && r.status < 400 && opts.redirect === "follow" && r.headers?.location) return exchange(new URL(r.headers.location, url).href, opts);
    return { status: r.status, statusText: "", headers: new Headers(r.headers ?? {}), text, bytes: Buffer.byteLength(text), finalUrl: url };
  }
  async function request(url, opts = {}) {
    const out = await exchange(url, opts);
    if (out.status >= 200 && out.status < 300) return out;
    throw Object.assign(new Error(`HTTP ${out.status}`), { status: out.status, body: out.text, retryAfter: out.headers.get("retry-after") });
  }
  const ctx = {
    transport: "http",
    fetchText: async (u, o) => (await request(u, o)).text,
    fetchJson: async (u, o) => JSON.parse((await request(u, o)).text),
    fetchResponse: async (u, o) => { const r = await request(u, o); return new Response(r.text, { status: r.status, headers: r.headers }); },
    fetchRaw: (u, o) => exchange(u, { redirect: "manual", ...o }),
  };
  return { ...real, exchange, request, makeContext: () => ({ ...ctx }), checkUrl: real.checkUrl, withScope: real.withScope, close: real.close, calls };
}
