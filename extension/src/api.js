// Talks to the local app only (host permission http://127.0.0.1:8765/*). The token is the app-issued ingest token;
// requests carry no cookies, never follow redirects and are never cached.

export const APP_ORIGIN = "http://127.0.0.1:8765";
export const TOKEN_PATTERN = /^jhp_it_[A-Za-z0-9_-]{43}$/;

async function post(fetchFn, path, token, body) {
  if (!TOKEN_PATTERN.test(String(token || ""))) {
    return { ok: false, status: 0, kind: "no_token", message: "Paste the token from the app (Settings, Sources) first." };
  }
  let response;
  try {
    response = await fetchFn(APP_ORIGIN + path, {
      method: "POST",
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
    });
  } catch (error) {
    return { ok: false, status: 0, kind: "offline", message: "The app did not answer at 127.0.0.1:8765 (not running, or it redirected the request). Is it running?" };
  }
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    data = null;
  }
  const status = response.status;
  if (status === 201 || status === 202) {
    const state = data && data.status === "duplicate" ? "duplicate" : "queued";
    return { ok: true, status, kind: state, message: state === "duplicate" ? "Already saved." : "Saved to your app." };
  }
  const errors = data && Array.isArray(data.errors) ? data.errors.slice(0, 3).map((e) => String(e).slice(0, 120)).join("; ") : "";
  const table = {
    401: ["unauthorized", "The app did not accept the token. Create a new one in the app."],
    403: ["forbidden", errors || "The app refused this request (is the extension switched on in Settings?)."],
    413: ["too_large", "The page text is too large to save."],
    415: ["bad_request", "The app could not read the request."],
    422: ["rejected", errors ? "The app rejected the posting: " + errors : "The app rejected the posting."],
    429: ["rate_limited", "Slow down: try again in " + Number((data && data.retry_after) || 2) + " s."],
  };
  const [kind, message] = table[status] || ["error", "The app answered " + status + "."];
  return { ok: false, status, kind, message };
}

export function sendPosting(fetchFn, token, body) {
  return post(fetchFn, "/api/ingest/v1/postings", token, body);
}

export function sendWallEvent(fetchFn, token, event) {
  return post(fetchFn, "/api/ingest/v1/events", token, event);
}
