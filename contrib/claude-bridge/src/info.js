// Version check and login status of the host's `claude`. The status answer holds booleans and the plan name only:
// the CLI's own output also has an e-mail address and an organisation id, which the bridge never passes on.
import { VERIFIED_CLI_VERSION } from "./limits.js";
import { runInfo } from "./runner.js";

const VERSION = /(\d+)\.(\d+)\.(\d+)/;

export function parseVersion(text) {
  const match = VERSION.exec(String(text));
  return match ? [Number(match[1]), Number(match[2]), Number(match[3])] : null;
}

export function compareVersions(a, b) {
  for (let i = 0; i < 3; i += 1) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
  return 0;
}

/** @returns {Promise<{ ok: boolean, version?: string, reason?: string }>} */
export async function checkCliVersion(config) {
  const run = await runInfo("version", config);
  if (run.spawnFailed || run.exitCode !== 0) return { ok: false, reason: "the claude command could not be started (is it installed and on PATH?)" };
  const found = parseVersion(run.stdout);
  if (found === null) return { ok: false, reason: "could not read the claude version" };
  const version = found.join(".");
  if (compareVersions(found, parseVersion(VERIFIED_CLI_VERSION)) < 0) {
    return { ok: false, version, reason: `claude ${version} is older than ${VERIFIED_CLI_VERSION}, the version the isolation flags were checked on: update claude` };
  }
  return { ok: true, version };
}

/** @returns {Promise<{ logged_in: boolean, plan?: string }>} */
export async function loginStatus(config) {
  const run = await runInfo("auth", config);
  if (run.spawnFailed || run.timedOut) return { logged_in: false };
  try {
    const data = JSON.parse(run.stdout);
    const result = { logged_in: data?.loggedIn === true };
    if (result.logged_in && typeof data.subscriptionType === "string" && /^[a-z_-]{1,20}$/.test(data.subscriptionType)) result.plan = data.subscriptionType;
    return result;
  } catch {
    return { logged_in: false };
  }
}
