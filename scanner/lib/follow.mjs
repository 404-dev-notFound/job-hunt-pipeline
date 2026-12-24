// Follow redirects by hand for user-supplied URLs (fetch-posting, liveness): every hop is URL-policy
// checked by the transport and robots.txt checked for its own host before it is requested, so a posting
// that redirects to a host whose robots.txt disallows the path is never fetched.

import { MAX_REDIRECTS } from "./transport.mjs";

/**
 * @param {any} transport
 * @param {(url: string) => Promise<{allowed: boolean, code: string, reason: string}>} gate
 * @param {string} url
 * @param {object} [opts] transport request options (redirect is forced to manual)
 * @returns {Promise<{page: any, robots: {allowed: boolean, code: string, reason: string}, hops: number}>}
 *   `robots` is the verdict that stopped the walk (allowed: false) or the last allowed verdict.
 */
export async function getFollowingRobots(transport, gate, url, opts = {}) {
  let current = url;
  let verdict;
  for (let hop = 0; hop <= MAX_REDIRECTS; hop++) {
    verdict = await gate(current);
    if (!verdict.allowed) return { page: null, robots: verdict, hops: hop, stoppedAt: current };
    const page = await transport.exchange(current, { ...opts, redirect: "manual" });
    const location = page.headers.get("location");
    if (page.status >= 300 && page.status < 400 && location) {
      const next = transport.checkUrl(new URL(location, current));
      if (new URL(current).protocol === "https:" && next.protocol !== "https:") {
        throw Object.assign(new Error("redirect downgrades to http"), { code: "SCANNER_BLOCKED_ADDRESS" });
      }
      current = next.href;
      continue;
    }
    return { page, robots: verdict, hops: hop, stoppedAt: null };
  }
  throw Object.assign(new Error(`redirected more than ${MAX_REDIRECTS} times`), { code: "too_many_redirects" });
}
