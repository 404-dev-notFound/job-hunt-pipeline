// POST /v1/fetch-posting: fetch ONE user-supplied posting URL (SSRF-guarded, robots-checked) and
// return a contract ScannerJob plus fetch metadata. The page is data: JSON-LD JobPosting when present, then the
// element the site marks as the description, otherwise title and visible text (trust flag `whole_page`: menus and
// footers are in it). A few vendors publish the text only through their public API (lib/posting-detail.mjs).

import { toScannerJob, httpsUrl } from "./map-job.mjs";
import { jobFromHtml } from "./html-extract.mjs";
import { detailApi, tlsFor } from "./posting-detail.mjs";
import { htmlToText } from "../vendor/providers/_html-to-text.mjs";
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

const PAGE_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5";

/** A vendor API answer as a raw job, or null when it is not the expected shape. */
function jobFromApi(api, text, pageUrl) {
  let body;
  try { body = JSON.parse(text); } catch { return null; }
  const found = api.read(body);
  if (!found?.title || !found.html) return null;
  return {
    title: found.title, url: pageUrl, company: found.company || new URL(pageUrl).hostname, location: found.location,
    description: htmlToText(found.html, { cap: 12000 }), descriptionHtml: found.html,
  };
}

function upstreamError(err) {
  if (err.code === "SCANNER_BLOCKED_ADDRESS") return new FetchPostingError(400, "blocked_url");
  if (err.code === "response_too_large" || err.code === "unsupported_content_type") return new FetchPostingError(422, err.code);
  return new FetchPostingError(502, err.timedOut ? "upstream_timeout" : "upstream_unreachable");
}

/**
 * @param {string} url
 * @param {{ transport: any, robotsCache?: import("./robots.mjs").BoundedPolicyCache }} deps `robotsCache` lets several
 *   fetches share one robots.txt per host
 */
export async function fetchPosting(url, { transport, robotsCache }) {
  const target = httpsUrl(url);
  if (!target) throw new FetchPostingError(400, "invalid_url");
  try { transport.checkUrl(target); } catch (e) { throw new FetchPostingError(400, e.code === "SCANNER_BLOCKED_ADDRESS" ? "blocked_url" : "invalid_url"); }

  const hosts = [];
  const onHit = (h) => hosts.push(h);
  const base = transport.makeContext();
  const ctx = { ...base, fetchRaw: (u, opts) => base.fetchRaw(u, { ...opts, tlsMinVersion: tlsFor(u) }) };
  const gate = makeRobotsGate(ctx, robotsCache ? { cache: robotsCache } : {});
  return transport.withScope({ onHit, robots: gate }, async () => {
    const api = detailApi(target);
    let walk;
    try {
      walk = await getFollowingRobots(transport, gate, api ? api.url : target, {
        maxBytes: MAX_PAGE_BYTES, tlsMinVersion: tlsFor(target), headers: { accept: api ? "application/json" : PAGE_ACCEPT },
      });
    } catch (err) {
      throw upstreamError(err);
    }
    const robots = robotsState(walk.robots);
    const meta = (finalUrl, jsonld) => ({ final_url: finalUrl, robots, jsonld, hosts: hosts.slice(0, MAX_META_HOSTS) });
    if (!walk.robots.allowed) {
      if (robots === "unreadable") robotsCache?.delete(new URL(walk.stoppedAt).origin); // maybe a passing outage: ask again next time
      throw new FetchPostingError(403, robots === "disallowed" ? "robots_disallowed" : "robots_unreadable", { fetch_meta: meta(httpsUrl(walk.stoppedAt) ?? target, false) });
    }
    const page = walk.page;
    if (page.status < 200 || page.status >= 300) throw new FetchPostingError(502, `upstream_http_${page.status}`);
    const finalUrl = api ? target : httpsUrl(page.finalUrl) ?? target;
    const found = api ? { raw: jobFromApi(api, page.text, target), jsonld: false, from: "api" } : jobFromHtml(page.text, finalUrl);
    if (!found.raw) throw new FetchPostingError(422, "unreadable_posting_no_detail");
    const mapped = toScannerJob(found.raw, { name: found.raw.company });
    if (!mapped.job) throw new FetchPostingError(422, `unreadable_posting_${mapped.dropped}`);
    const flags = [...(found.jsonld || api ? [] : ["no_jsonld"]), ...(found.from === "page" ? ["whole_page"] : []), "user_url"];
    mapped.job.trust = { score: found.jsonld || api ? 0.8 : 0.5, flags: [...mapped.job.trust.flags, ...flags].slice(0, 20) };
    return { job: mapped.job, fetch_meta: meta(finalUrl, found.jsonld) };
  });
}
