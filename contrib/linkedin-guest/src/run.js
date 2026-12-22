// One run of the guest search: consent first, then strict limits, pacing and "stop at the first wall".
import { guardedGet, WallError } from "./guarded-fetch.js";
import { buildBody, checkApp, postPosting, postWall } from "./ingest.js";
import { DETAIL_URL, SEARCH_URL, jobageToTPR, parseJobCards, parseJobDetail, stripInvisible, workTypeFlag } from "./parse.js";
import { Pacer } from "./pacing.js";
import { loadState, refusal, saveState, withRun, withWall } from "./state.js";

export const LIMITS = { maxPagesPerQuery: 3, maxQueries: 5, maxDetailsPerRun: 20 };
export const WARNING = [
  "WARNING (read this): automated access to LinkedIn is against LinkedIn's Terms of Service.",
  "This tool reads LinkedIn's public guest pages from your own IP address, slowly, without logging in. LinkedIn may",
  "throttle or block your IP; nobody can predict how or when. You use it on your own responsibility.",
].join("\n");

export const EXIT = { OK: 0, REFUSED: 2, WALL: 3, ERROR: 1 };

function searchUrl(query, location, page, jobage, remote) {
  const params = new URLSearchParams({ keywords: query, location, start: String((page - 1) * 10) });
  const tpr = jobageToTPR(jobage);
  if (tpr) params.set("f_TPR", tpr);
  const wt = workTypeFlag(remote);
  if (wt) params.set("f_WT", wt);
  return `${SEARCH_URL}?${params.toString()}`;
}

/**
 * @param {{queries: string[], location: string, jobage?: number, remote?: string, accepted: boolean, token: string,
 *          appBase: string, statePath: string}} options
 * @param {{fetchFn?: Function, appFetch?: Function, pacer?: Pacer, now?: () => number, log?: (m: string) => void}} deps
 */
export async function run(options, deps = {}) {
  const { fetchFn = fetch, appFetch = fetch, pacer = new Pacer(), now = Date.now, log = () => {} } = deps;
  const summary = { exit: EXIT.OK, requests: 0, posted: 0, duplicates: 0, rejected: 0, wall: null, message: "" };
  if (!options.accepted) {
    return { ...summary, exit: EXIT.REFUSED, message: "Off by default: pass --i-accept-the-risk after reading the warning." };
  }
  if (!options.token) return { ...summary, exit: EXIT.REFUSED, message: "Set JHP_INGEST_TOKEN to a contrib ingest token from your app." };
  if (!options.location || options.queries.length === 0) return { ...summary, exit: EXIT.REFUSED, message: "Give --location and at least one --query." };
  if (options.queries.length > LIMITS.maxQueries) return { ...summary, exit: EXIT.REFUSED, message: `At most ${LIMITS.maxQueries} queries per run.` };

  let state = loadState(options.statePath);
  const stop = refusal(state, now());
  if (stop) return { ...summary, exit: EXIT.REFUSED, message: stop };
  const app = await checkApp(appFetch, options.appBase, options.token);
  if (!app.ok) return { ...summary, exit: EXIT.ERROR, message: app.message };
  state = withRun(state, now());
  saveState(options.statePath, state);

  const counted = { fetchFn: async (...args) => { summary.requests += 1; return fetchFn(...args); } };
  const seen = new Set();
  let details = 0;
  try {
    for (const query of options.queries) {
      for (let page = 1; page <= LIMITS.maxPagesPerQuery; page++) {
        const html = await guardedGet(searchUrl(query, options.location, page, options.jobage, options.remote), { ...counted, pacer });
        const cards = stripInvisible(parseJobCards(html));
        if (cards.length === 0) break;
        for (const card of cards) {
          if (seen.has(card.id)) continue;
          seen.add(card.id);
          if (details >= LIMITS.maxDetailsPerRun) break;
          details += 1;
          const detailHtml = await guardedGet(`${DETAIL_URL}/${encodeURIComponent(card.id)}`, { ...counted, pacer });
          if (!detailHtml) continue;
          const job = stripInvisible(parseJobDetail(detailHtml, card.id));
          if (!job.title || !job.description || job.isActive === false) continue;
          let result;
          try {
            result = await postPosting(appFetch, options.appBase, options.token, buildBody(job));
          } catch {
            return { ...summary, exit: EXIT.ERROR, message: "Your app stopped answering; stopping the run. Nothing else was requested." };
          }
          if (result.status === 201) summary[result.data?.status === "duplicate" ? "duplicates" : "posted"] += 1;
          else if (result.status === 401 || result.status === 403) return { ...summary, exit: EXIT.ERROR, message: `The app refused the token or the tier (${result.status}); stopping.` };
          else if (result.status === 429) return { ...summary, exit: EXIT.ERROR, message: "The app asked us to slow down (429); stopping, run again later." };
          else summary.rejected += 1;
          log(`saved ${card.id}`);
        }
        if (details >= LIMITS.maxDetailsPerRun) break;
      }
      if (details >= LIMITS.maxDetailsPerRun) break;
    }
  } catch (error) {
    if (!(error instanceof WallError)) throw error;
    saveState(options.statePath, withWall(state, now()));
    try {
      await postWall(appFetch, options.appBase, options.token, error.wall, error.evidence);
    } catch {
      // reporting is best effort; the run still ends here
    }
    return { ...summary, exit: EXIT.WALL, wall: error.wall, message: `Stopped at the first wall (${error.wall}). Nothing was retried.` };
  }
  return { ...summary, message: `Done: ${summary.posted} new, ${summary.duplicates} already saved.` };
}
