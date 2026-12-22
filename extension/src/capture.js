// One click, one page: read the visible page, stop at any wall, otherwise send ONE posting to the local app.
// Dependencies (chrome APIs, fetch, clock) are injected so the whole flow runs in tests.

import { pickAdapter } from "./adapters.js";
import { sendPosting, sendWallEvent } from "./api.js";
import { extractPage } from "./extract-page.js";
import { buildPosting } from "./normalize.js";
import { detectWall, WALL_RULES } from "./walls.js";

export const EXTRACT_LIMITS = { maxJsonLdBlocks: 10, maxJsonLdChars: 200000, maxDescriptionChars: 120000 };

export const MESSAGES = {
  login: "Not saved: this page asks you to sign in. Sign in yourself, open the job and click again.",
  captcha: "Not saved: the page shows a CAPTCHA. Nothing was clicked or solved.",
  human_check: "Not saved: the page asks you to verify you are human. Nothing was clicked or solved.",
  blocked: "Not saved: the site blocked this request.",
  rate_limited: "Not saved: the site says too many requests.",
  extraction_failed: "Not saved: could not read a job title and description on this page.",
};

/**
 * @param {{tab: {id: number, url?: string}, token: string, run: Function, fetchFn: Function, now: () => string, newId: () => string, makeParser: () => object}} deps
 *   run(tabId, func, args) executes `func` in the page and resolves with its return value.
 */
export async function captureCurrentPage(deps) {
  const { tab, token } = deps;
  const adapter = pickAdapter(tab.url || "");
  let raw;
  try {
    raw = await deps.run(tab.id, extractPage, [{ ...EXTRACT_LIMITS, selectors: adapter.selectors }]);
  } catch (error) {
    return { status: "error", message: "Chrome did not let the extension read this page." };
  }
  if (!raw || typeof raw !== "object") return { status: "error", message: "The page returned nothing to read." };

  const wall = detectWall(raw, WALL_RULES);
  if (wall) {
    return reportWall(deps, adapter, raw, wall.wall, wall.evidence);
  }
  const built = buildPosting(raw, adapter, { newId: deps.newId, now: deps.now, makeParser: deps.makeParser });
  if (!built.ok) {
    return reportWall(deps, adapter, raw, "extraction_failed", built.reason);
  }
  const result = await sendPosting(deps.fetchFn, token, built.body);
  return { status: result.ok ? "saved" : "error", kind: result.kind, message: result.message, title: built.body.title, company: built.body.company };
}

async function reportWall(deps, adapter, raw, wall, evidence) {
  const event = { type: "wall", source: adapter.source, wall, url: safeUrl(raw.url), at: deps.now(), evidence: String(evidence).slice(0, 300) };
  const sent = event.url ? await sendWallEvent(deps.fetchFn, deps.token, event) : { ok: false };
  return { status: "wall", wall, message: MESSAGES[wall] + (sent.ok ? " (Reported to your app.)" : ""), reported: Boolean(sent.ok) };
}

function safeUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" ? parsed.origin + parsed.pathname : null;
  } catch (error) {
    return null;
  }
}
