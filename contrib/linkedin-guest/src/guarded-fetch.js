// The only code that talks to LinkedIn. Rules, all enforced here:
// - only https://www.linkedin.com/jobs-guest/jobs/api/... (a fixed host and path prefix; no URL from a response is
//   ever followed), no cookies, no credentials, honest user agent;
// - redirects are never followed: a redirect from these endpoints means an auth wall or a block, so we stop;
// - the first 429 / 999 / 401 / 403, auth wall, CAPTCHA or human check ends the run: no retry, no waiting it out;
// - a 5xx gets exactly one retry after the normal 8-15 s wait, then the run ends;
// - response bodies are capped at 2 MB.

export const ALLOWED_PREFIX = "https://www.linkedin.com/jobs-guest/jobs/api/";
export const USER_AGENT = "jhp-linkedin-guest/0.1 (+https://github.com/404-dev-notFound/job-hunt-pipeline; personal use)";
export const MAX_BODY_BYTES = 2 * 1024 * 1024;
export const TIMEOUT_MS = 15000;

export class WallError extends Error {
  constructor(wall, evidence) {
    super(`wall: ${wall} (${evidence})`);
    this.wall = wall;
    this.evidence = evidence;
  }
}

export function assertAllowedUrl(url) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    throw new Error("refusing a malformed URL");
  }
  // Judge the NORMALISED URL (dot segments resolved, host lower-cased), and request exactly that string.
  if (!parsed.href.startsWith(ALLOWED_PREFIX) || parsed.protocol !== "https:" || parsed.hostname !== "www.linkedin.com" || parsed.username || parsed.password || parsed.port) {
    throw new Error("refusing a URL outside LinkedIn's jobs-guest API");
  }
  return parsed.href;
}

const WALL_BY_STATUS = { 401: "login", 403: "blocked", 429: "rate_limited", 999: "blocked" };
const WALL_BODY = [
  ["captcha", /captcha|g-recaptcha|hcaptcha/i],
  ["human_check", /verify you are human|are you a robot|just a moment|security check/i],
  ["login", /authwall|checkpoint\/challenge|sign in to (?:view|continue)|join linkedin to see/i],
];

// The body is read chunk by chunk and the download is cancelled the moment it passes the cap.
async function readCapped(response) {
  const declared = Number(response.headers.get("content-length"));
  if (declared > MAX_BODY_BYTES) throw new WallError("blocked", "response too large");
  if (!response.body) return "";
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.length;
    if (total > MAX_BODY_BYTES) {
      await reader.cancel();
      throw new WallError("blocked", "response too large");
    }
    chunks.push(value);
  }
  return Buffer.concat(chunks).toString("utf8");
}

/** @returns {Promise<string>} the response HTML, or "" for a 404. Throws WallError to stop the run. */
export async function guardedGet(url, { fetchFn = fetch, pacer }) {
  const target = assertAllowedUrl(url);
  for (let attempt = 0; attempt < 2; attempt++) {
    await pacer.beforeRequest();
    let response;
    try {
      response = await fetchFn(target, {
        method: "GET",
        redirect: "manual",
        credentials: "omit",
        headers: { "User-Agent": USER_AGENT, Accept: "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9" },
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
    } catch {
      throw new WallError("blocked", "network error");
    }
    const status = response.status;
    if (WALL_BY_STATUS[status]) throw new WallError(WALL_BY_STATUS[status], `HTTP ${status}`);
    if (status >= 300 && status < 400) {
      const target = String(response.headers.get("location") || "");
      throw new WallError(/authwall|login|checkpoint|uas\//i.test(target) ? "login" : "blocked", `HTTP ${status} redirect`);
    }
    if (status >= 500) {
      if (attempt === 0) continue;
      throw new WallError("blocked", `HTTP ${status}`);
    }
    if (status === 404) return "";
    if (status !== 200) throw new WallError("blocked", `HTTP ${status}`);
    const body = await readCapped(response);
    const head = body.slice(0, 6000);
    for (const [wall, pattern] of WALL_BODY) {
      if (pattern.test(head)) throw new WallError(wall, "wall text in response");
    }
    return body;
  }
  throw new WallError("blocked", "unreachable");
}
