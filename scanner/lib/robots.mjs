// robots.txt gate for every page-level fetch the scanner makes.
//
// The parser and the fail-closed decision table live in vendor/lib/robots-check.mjs (RFC 9309: own
// group else `*`, longest match, Disallow wins ties, 4xx other than 401/403 and 404/410 handled as the
// RFC says, 5xx and unreadable bodies deny). This module binds it to the scanner's guarded transport,
// bounds the cache, and exposes the three-state result the contract needs.

import { robotsAllows as vendoredRobotsAllows, ROBOTS_MAX_BYTES } from "../vendor/lib/robots-check.mjs";
import { USER_AGENT } from "./user-agent.mjs";
import { scope } from "./scope.mjs";

export const ROBOTS_CACHE_MAX_ORIGINS = 2_000;
export const ROBOTS_CACHE_TTL_MS = 6 * 60 * 60 * 1000;

/** Map-like cache with a size bound and a TTL; the vendored code only needs get/set. */
export class BoundedPolicyCache {
  constructor({ max = ROBOTS_CACHE_MAX_ORIGINS, ttlMs = ROBOTS_CACHE_TTL_MS, now = Date.now } = {}) {
    this.max = max;
    this.ttlMs = ttlMs;
    this.now = now;
    this.entries = new Map();
  }

  get(key) {
    const hit = this.entries.get(key);
    if (!hit) return undefined;
    if (this.now() - hit.at > this.ttlMs) {
      this.entries.delete(key);
      return undefined;
    }
    return hit.value;
  }

  set(key, value) {
    this.entries.delete(key);
    this.entries.set(key, { value, at: this.now() });
    while (this.entries.size > this.max) this.entries.delete(this.entries.keys().next().value);
    return this;
  }

  clear() {
    this.entries.clear();
  }
}

/**
 * Build a robots gate bound to a transport context (needs `fetchRaw`).
 * @param {{ fetchRaw: Function }} ctx
 * @param {{ cache?: BoundedPolicyCache, timeoutMs?: number }} [opts]
 * @returns {(url: string) => Promise<{allowed: boolean, code: string, reason: string, crawlDelay?: number|null}>}
 */
export function makeRobotsGate(ctx, { cache = new BoundedPolicyCache(), timeoutMs } = {}) {
  const fetchImpl = async (url, init) => {
    const out = await ctx.fetchRaw(url, {
      redirect: "manual",
      headers: init.headers,
      maxBytes: ROBOTS_MAX_BYTES,
      timeoutMs: init.timeoutMs,
    });
    return { status: out.status, headers: out.headers, text: async () => out.text };
  };
  return (url) => vendoredRobotsAllows(url, { fetchImpl, cache, userAgent: USER_AGENT, ...(timeoutMs ? { timeoutMs } : {}) });
}

/** Contract `fetch_meta.robots` value for a gate verdict. */
export function robotsState(verdict) {
  if (verdict.allowed) return "allowed";
  return verdict.code === "robots_disallowed" ? "disallowed" : "unreadable";
}

/**
 * The gate the vendored providers call. It resolves the gate of the current scan scope
 * (`scope.getStore().robots`); with no scope there is no policy to consult, so it denies.
 * @param {string} url
 */
export async function robotsAllows(url) {
  const gate = scope.getStore()?.robots;
  if (typeof gate !== "function") return { allowed: false, code: "robots_unavailable", reason: "has no robots gate in this scope" };
  return gate(url);
}
