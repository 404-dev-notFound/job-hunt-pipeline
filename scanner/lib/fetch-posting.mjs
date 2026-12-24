// POST /v1/fetch-posting: fetch ONE user-supplied posting URL (SSRF-guarded, robots-checked) and
// return a contract ScannerJob plus fetch metadata. The page is data: JSON-LD JobPosting when
// present, otherwise title and visible text.

import { toScannerJob, httpsUrl } from "./map-job.mjs";
import { extractJsonLd, findJobPosting, jobFromJsonLd, jobFromPage } from "./html-extract.mjs";
import { makeRobotsGate, robotsState } from "./robots.mjs";
import { getFollowingRobots } from "./follow.mjs";

export class FetchPostingError extends Error {
  constructor(status, code, extra = {}) {
    super(code);
    this.status = status;
    this.code = code;
    this.extra = extra;
  }
}

const MAX_PAGE_BYTES = 2 * 1024 * 1024;
const MAX_META_HOSTS = 20;

/**
 * @param {string} url
 * @param {{ transport: any }} deps
 */
export async function fetchPosting(url, { transport }) {
  const target = httpsUrl(url);
  if (!target) throw new FetchPostingError(400, "invalid_url");
  try { transport.checkUrl(target); } catch (e) { throw new FetchPostingError(400, e.code === "SCANNER_BLOCKED_ADDRESS" ? "blocked_url" : "invalid_url"); }

  const hosts = [];
  const onHit = (h) => hosts.push(h);
  const ctx = transport.makeContext();
  const gate = makeRobotsGate(ctx);
  return transport.withScope({ onHit, robots: gate }, async () => {
    let walk;
    try {
      walk = await getFollowingRobots(transport, gate, target, { maxBytes: MAX_PAGE_BYTES, headers: { accept: "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5" } });
    } catch (err) {
      if (err.code === "SCANNER_BLOCKED_ADDRESS") throw new FetchPostingError(400, "blocked_url");
      if (err.code === "response_too_large" || err.code === "unsupported_content_type") throw new FetchPostingError(422, err.code);
      throw new FetchPostingError(502, err.timedOut ? "upstream_timeout" : "upstream_unreachable");
    }
    const robots = robotsState(walk.robots);
    const meta = (finalUrl, jsonld) => ({ final_url: finalUrl, robots, jsonld, hosts: hosts.slice(0, MAX_META_HOSTS) });
    if (!walk.robots.allowed) {
      throw new FetchPostingError(403, robots === "disallowed" ? "robots_disallowed" : "robots_unreadable", { fetch_meta: meta(httpsUrl(walk.stoppedAt) ?? target, false) });
    }
    const page = walk.page;
    if (page.status < 200 || page.status >= 300) throw new FetchPostingError(502, `upstream_http_${page.status}`);
    const finalUrl = httpsUrl(page.finalUrl) ?? target;
    const posting = findJobPosting(extractJsonLd(page.text));
    const raw = posting ? jobFromJsonLd(posting, finalUrl) : jobFromPage(page.text, finalUrl);
    raw.descriptionHtml = raw.descriptionHtml ?? undefined;
    const mapped = toScannerJob(raw, { name: raw.company });
    if (!mapped.job) throw new FetchPostingError(422, `unreadable_posting_${mapped.dropped}`);
    mapped.job.trust = { score: posting ? 0.8 : 0.5, flags: [...mapped.job.trust.flags, ...(posting ? [] : ["no_jsonld"]), "user_url"].slice(0, 20) };
    return { job: mapped.job, fetch_meta: meta(finalUrl, Boolean(posting)) };
  });
}
