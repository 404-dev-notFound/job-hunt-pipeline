// Where the text of ONE posting lives, for lib/fetch-posting.mjs.
//
// Most career sites render the posting on the server (JSON-LD, or a marked description element). Two families do not:
// Oracle Recruiting Cloud ships an empty shell, and Greenhouse boards publish the same text through their public job-board
// API. For those, `detailApi` maps the posting URL to the vendor's own public JSON endpoint. The endpoint is requested
// through the same guarded transport and robots gate as a page. All input is untrusted; every scan here is linear.

import { decodeEntities } from "../vendor/providers/_html-entities.mjs";
import { asciiLower, attrValue, clip, openingTags } from "./safe-html.mjs";

const MAX_REGION_SCAN = 2 * 1024 * 1024;
const MAX_REGION_TAGS = 60_000;
/** A description shorter than this is a teaser, not a posting: the next place is tried. */
export const MIN_DESCRIPTION_CHARS = 300;

const str = (v) => (typeof v === "string" ? v : "");
const segments = (url) => url.pathname.split("/").filter(Boolean);
const SAFE_ID = /^[A-Za-z0-9._-]{1,100}$/;

/** https://<tenant>.oraclecloud.com/hcmUI/CandidateExperience/<lang>/sites/<site>/job/<id> */
function oracleApi(url) {
  if (!url.hostname.endsWith(".oraclecloud.com")) return null;
  const segs = segments(url);
  const site = segs[segs.indexOf("sites") + 1];
  const id = segs[segs.indexOf("job") + 1];
  if (!segs.includes("sites") || !segs.includes("job") || !SAFE_ID.test(site ?? "") || !SAFE_ID.test(id ?? "")) return null;
  return {
    url: `https://${url.hostname}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%22${id}%22,siteNumber=${site}`,
    read(body) {
      const item = Array.isArray(body?.items) ? body.items[0] : null;
      if (!item || typeof item !== "object") return null;
      const parts = [
        ["", item.ExternalDescriptionStr], ["Responsibilities", item.ExternalResponsibilitiesStr],
        ["Qualifications", item.ExternalQualificationsStr], ["About the company", item.CorporateDescriptionStr],
      ];
      const html = parts.filter(([, text]) => str(text).trim()).map(([head, text]) => `${head ? `<h3>${head}</h3>` : ""}${text}`).join("\n");
      return { title: str(item.Title), company: "", location: str(item.PrimaryLocation), html };
    },
  };
}

const GREENHOUSE_HOSTS = new Set(["job-boards.greenhouse.io", "boards.greenhouse.io", "job-boards.eu.greenhouse.io", "boards.eu.greenhouse.io"]);

/** https://job-boards.greenhouse.io/<board>/jobs/<id> */
function greenhouseApi(url) {
  if (!GREENHOUSE_HOSTS.has(url.hostname)) return null;
  const [board, word, id] = segments(url);
  if (word !== "jobs" || !SAFE_ID.test(board ?? "") || !/^\d{1,20}$/.test(id ?? "")) return null;
  return {
    url: `https://boards-api.greenhouse.io/v1/boards/${board}/jobs/${id}`,
    read(body) {
      if (!body || typeof body !== "object") return null;
      return { title: str(body.title), company: str(body.company_name), location: str(body.location?.name), html: decodeEntities(str(body.content)) };
    },
  };
}

/** The vendor's public detail endpoint for a posting URL, or null when the page itself is the source. */
export function detailApi(href) {
  const url = new URL(href);
  return oracleApi(url) ?? greenhouseApi(url);
}

/** Workday refuses anything below TLS 1.3 from automated clients (it answers 429). */
export function tlsFor(href) {
  const host = new URL(href).hostname;
  return host.endsWith(".myworkdayjobs.com") || host.endsWith(".myworkdaysite.com") ? "TLSv1.3" : undefined;
}

const isRegion = (attrs) => asciiLower(attrValue(attrs, "itemprop") ?? "") === "description"
  || (attrValue(attrs, "class") ?? "").split(/\s+/).some((c) => asciiLower(c) === "jobdescription");

/**
 * Inner HTML of the element a career site marks as the posting's description: schema.org microdata
 * (`itemprop="description"`: SAP SuccessFactors, SmartRecruiters) or SuccessFactors' `jobdescription` class. "" when there
 * is none. The element's end is found by counting tags of its own name, in one forward pass.
 */
export function descriptionRegion(html) {
  const s = clip(html, MAX_REGION_SCAN);
  const names = ["div", "span", "section", "article"];
  const start = openingTags(s, { limit: MAX_REGION_TAGS, names }).find((t) => isRegion(t.attrs) && !t.attrs.endsWith("/"));
  if (!start) return "";
  const lower = asciiLower(s);
  const open = `<${start.name}`;
  const close = `</${start.name}`;
  const endsName = (at) => !/[a-z0-9:_-]/.test(lower[at] ?? " ");
  let depth = 1;
  let nextOpen = lower.indexOf(open, start.end);
  let nextClose = lower.indexOf(close, start.end);
  while (nextClose !== -1) {
    if (nextOpen !== -1 && nextOpen < nextClose) {
      if (endsName(nextOpen + open.length)) depth++;
      nextOpen = lower.indexOf(open, nextOpen + open.length);
      continue;
    }
    if (endsName(nextClose + close.length) && --depth === 0) return s.slice(start.end + 1, nextClose);
    nextClose = lower.indexOf(close, nextClose + close.length);
  }
  return s.slice(start.end + 1);
}
