// POST /v1/liveness: is a stored posting still open?
//
// Policy: only EXPLICIT closure evidence yields `expired` (an ATS saying the posting does not
// exist, an HTTP 404/410 on the posting page, or a closure banner the classifier recognises).
// Anything unreadable, blocked, rate limited, unreachable or ambiguous is `uncertain`. A page that
// reads as a normal open posting is `live`. robots.txt is honoured before every page fetch; a
// refused or unreadable robots.txt makes the item `uncertain`, never `expired`.

import { classifyLiveness, isClosureEvidence } from "../vendor/lib/liveness-core.mjs";
import { applyControls, pageText } from "./html-extract.mjs";
import { httpsUrl } from "./map-job.mjs";
import { makeRobotsGate } from "./robots.mjs";
import { getFollowingRobots } from "./follow.mjs";

export const MAX_ITEMS = 200;
export const MAX_HOSTS = 1000;
const MAX_PAGE_BYTES = 1024 * 1024;
const REASON = /^[a-z0-9_]{1,40}$/;

const reason = (code) => (REASON.test(code) ? code : String(code).toLowerCase().replace(/[^a-z0-9_]/g, "_").slice(0, 40) || "unknown");
const item = (url, state, code) => ({ url, state, reason_code: reason(code) });

/** ATS "does this posting still exist" endpoints with an unambiguous 404 for a removed posting. */
function atsEndpoint(identity) {
  if (!identity) return null;
  const { ats_provider: provider, board_slug: board, posting_id: id } = identity;
  const safe = (s) => typeof s === "string" && /^[A-Za-z0-9._-]{1,100}$/.test(s);
  if (!safe(board) || !safe(id)) return null;
  if (provider === "greenhouse") return `https://boards-api.greenhouse.io/v1/boards/${board}/jobs/${id}`;
  if (provider === "lever") return `https://api.lever.co/v0/postings/${board}/${id}`;
  return null;
}

async function checkOne(query, { transport, gate }) {
  const url = httpsUrl(query.url);
  if (!url) return item(String(query.url).slice(0, 2048), "uncertain", "invalid_url");
  try { transport.checkUrl(url); } catch { return item(url, "uncertain", "blocked_url"); }

  const api = atsEndpoint(query.listingIdentity);
  if (api) {
    try {
      const out = await transport.request(api, { redirect: "error", maxBytes: 512 * 1024 });
      if (out.status >= 200 && out.status < 300) return item(url, "live", "ats_listed");
    } catch (err) {
      if (err.status === 404) return item(url, "expired", "ats_not_found");
      if (err.status === 429) return item(url, "uncertain", "rate_limited");
      // other failures fall through to the page check
    }
  }

  let walk;
  try {
    walk = await getFollowingRobots(transport, gate, url, { maxBytes: MAX_PAGE_BYTES, headers: { accept: "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5" } });
  } catch (err) {
    if (err.code === "SCANNER_BLOCKED_ADDRESS") return item(url, "uncertain", "blocked_url");
    return item(url, "uncertain", err.timedOut ? "timeout" : "unreachable");
  }
  if (!walk.robots.allowed) return item(url, "uncertain", walk.robots.code === "robots_disallowed" ? "robots_disallowed" : "robots_unreadable");
  const page = walk.page;
  if (page.status === 404 || page.status === 410) return item(url, "expired", `http_${page.status}`);
  if (page.status === 429) return item(url, "uncertain", "rate_limited");
  if (page.status < 200 || page.status >= 300) return item(url, "uncertain", `http_${page.status}`);
  const result = classifyLiveness({
    status: page.status, requestedUrl: url, finalUrl: page.finalUrl, bodyText: pageText(page.text), applyControls: applyControls(page.text),
  });
  if (isClosureEvidence(result)) return item(url, "expired", result.code ?? "closed");
  if (result.result === "active") return item(url, "live", result.code ?? "active");
  return item(url, "uncertain", result.code ?? "uncertain");
}

/** @param {{items: any[]}} request @param {{transport: any}} deps */
export async function checkLiveness(request, { transport }) {
  const hosts = [];
  const ctx = transport.makeContext();
  const gate = makeRobotsGate(ctx);
  const items = await transport.withScope({ onHit: (h) => { if (hosts.length < MAX_HOSTS) hosts.push(h); }, robots: gate }, async () => {
    const out = [];
    for (const q of request.items) out.push(await checkOne(q, { transport, gate }));
    return out;
  });
  return { items, hosts };
}

const PROVIDER_ID = /^[a-z0-9][a-z0-9-]{0,39}$/;

/** Validate a LivenessRequest body; returns the normalised request or throws a string reason. */
export function validateLivenessRequest(body) {
  if (!body || typeof body !== "object" || Array.isArray(body) || Object.keys(body).some((k) => k !== "items")) throw new Error("body must be {items}");
  if (!Array.isArray(body.items) || body.items.length > MAX_ITEMS) throw new Error("items must be a list of at most 200");
  return {
    items: body.items.map((q, i) => {
      if (!q || typeof q !== "object" || Array.isArray(q)) throw new Error(`items[${i}] must be an object`);
      for (const k of Object.keys(q)) if (!["url", "provider", "listingIdentity"].includes(k)) throw new Error(`items[${i}]: unknown field ${k}`);
      if (typeof q.url !== "string" || q.url.length < 9 || q.url.length > 2048) throw new Error(`items[${i}].url is invalid`);
      if (q.provider != null && (typeof q.provider !== "string" || !PROVIDER_ID.test(q.provider))) throw new Error(`items[${i}].provider is invalid`);
      const id = q.listingIdentity;
      if (id != null && (typeof id !== "object" || ["ats_provider", "board_slug", "posting_id"].some((k) => typeof id[k] !== "string" || id[k].length < 1 || id[k].length > 200))) throw new Error(`items[${i}].listingIdentity is invalid`);
      return { url: q.url, provider: q.provider ?? null, listingIdentity: id ?? null };
    }),
  };
}
