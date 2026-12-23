// Turns the CLI's single JSON result (and its exit code) into the bridge's answer. The model's text is returned only
// on success and only as data. On every failure the answer carries a fixed message per error kind: the CLI's own
// error text is matched here but never copied into the reply or the log.

export const ERROR_KINDS = Object.freeze(["rate_limited", "not_logged_in", "timeout", "bad_output", "bridge_error"]);
export const MESSAGES = Object.freeze({
  rate_limited: "Your Claude subscription usage limit was reached, or Claude is busy. Try again later.",
  not_logged_in: "The claude CLI on the host is not logged in. Run `claude` once on the host and log in.",
  timeout: "The claude CLI did not answer in time.",
  bad_output: "The claude CLI returned something that is not usable.",
  bridge_error: "The claude CLI could not be run.",
  too_large: "The claude CLI printed more than the bridge allows.",
});

const NOT_LOGGED_IN = /(not logged in|please run \/login|\/login|invalid api key|authentication[_ ](error|failed)|oauth token (has )?expired|unauthori[sz]ed|no_credential|invalid[_ ]credential)/i;
const RATE_LIMITED = /(rate[_ -]?limit|usage limit|limit reached|hit your limit|too many requests|overloaded|quota|try again later|at capacity)/i;

const fail = (error_kind, extra = {}) => ({ ok: false, error_kind, message: MESSAGES[error_kind], ...extra });
const count = (value) => (Number.isFinite(value) && value >= 0 ? Math.floor(value) : 0);

function classifyFailure(result) {
  const status = Number(result.api_error_status);
  const tag = String(result.api_error ?? "");
  const text = String(result.result ?? "");
  if (status === 401 || status === 403 || NOT_LOGGED_IN.test(tag) || NOT_LOGGED_IN.test(text)) return "not_logged_in";
  if (status === 429 || status === 503 || status === 529 || RATE_LIMITED.test(tag) || RATE_LIMITED.test(text)) return "rate_limited";
  if (String(result.subtype ?? "").startsWith("error_max") || tag === "max_output_tokens") return "bad_output";
  return "bridge_error";
}

function usageOf(result) {
  const usage = result.usage && typeof result.usage === "object" ? result.usage : {};
  return {
    input_tokens: count(usage.input_tokens),
    output_tokens: count(usage.output_tokens),
    cache_read_tokens: count(usage.cache_read_input_tokens),
    cache_write_tokens: count(usage.cache_creation_input_tokens),
  };
}

/**
 * @param {string} stdout
 * @param {number | null} exitCode
 * @param {{ expectStructured: boolean }} options
 */
export function parseCliResult(stdout, exitCode, { expectStructured }) {
  let result;
  try {
    result = JSON.parse(stdout);
  } catch {
    return fail(exitCode === 0 ? "bad_output" : "bridge_error");
  }
  if (result === null || typeof result !== "object" || Array.isArray(result) || result.type !== "result") return fail("bad_output");
  if (result.is_error === true || (exitCode !== 0 && exitCode !== null)) return fail(classifyFailure(result));
  if (Array.isArray(result.permission_denials) && result.permission_denials.length > 0) return fail("bad_output", { refused_tool_use: true });
  const base = { ok: true, usage: usageOf(result) };
  // The CLI reports a dollar figure; it is returned as information only and must never be counted against money caps.
  if (Number.isFinite(result.total_cost_usd)) base.notional_cost_usd = result.total_cost_usd;
  if (expectStructured) {
    const data = result.structured_output;
    if (data === null || typeof data !== "object" || Array.isArray(data)) return fail("bad_output");
    return { ...base, structured: data };
  }
  if (typeof result.result !== "string" || result.result === "") return fail("bad_output");
  return { ...base, text: result.result };
}
