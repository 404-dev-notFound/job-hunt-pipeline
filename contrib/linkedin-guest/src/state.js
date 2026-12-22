// Local run state: at most 2 runs per 24 h, and the source pauses itself after 3 walls in 24 h until the user
// deletes the state file. The file holds timestamps and wall kinds only (no URLs, no cookies, no tokens).
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";

export const MAX_RUNS_PER_DAY = 2;
export const WALLS_BEFORE_PAUSE = 3;
const DAY_MS = 24 * 60 * 60 * 1000;

export function loadState(path) {
  try {
    if (!existsSync(path)) return { runs: [], walls: [] };
    const data = JSON.parse(readFileSync(path, "utf8"));
    return { runs: Array.isArray(data.runs) ? data.runs.filter(Number.isFinite) : [], walls: Array.isArray(data.walls) ? data.walls.filter(Number.isFinite) : [] };
  } catch {
    return { runs: [], walls: [] };
  }
}

export function saveState(path, state) {
  const temp = `${path}.tmp`;
  writeFileSync(temp, JSON.stringify(state), { mode: 0o600 });
  renameSync(temp, path);
}

const recent = (stamps, now) => stamps.filter((t) => now - t < DAY_MS);

export function refusal(state, now) {
  if (recent(state.walls, now).length >= WALLS_BEFORE_PAUSE) {
    return "LinkedIn showed walls three times in the last 24 hours; this source is paused. Delete the state file to re-enable it.";
  }
  if (recent(state.runs, now).length >= MAX_RUNS_PER_DAY) return "At most 2 runs per 24 hours; try again later.";
  return null;
}

export const withRun = (state, now) => ({ ...state, runs: [...recent(state.runs, now), now] });
export const withWall = (state, now) => ({ ...state, walls: [...recent(state.walls, now), now] });
