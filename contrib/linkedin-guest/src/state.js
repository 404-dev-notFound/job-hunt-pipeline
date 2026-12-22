// Local run state: at most 2 runs per 24 h. Three walls within 24 h set `paused: true`, which STAYS set until the
// user deletes the state file. A state file that cannot be read or has the wrong shape stops the tool (it never
// silently resets the limits). The file holds timestamps and a flag only (no URLs, no cookies, no tokens).
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";

export const MAX_RUNS_PER_DAY = 2;
export const WALLS_BEFORE_PAUSE = 3;
const DAY_MS = 24 * 60 * 60 * 1000;

const isStamps = (value) => Array.isArray(value) && value.every((t) => Number.isFinite(t));

export function loadState(path) {
  if (!existsSync(path)) return { runs: [], walls: [], paused: false };
  try {
    const data = JSON.parse(readFileSync(path, "utf8"));
    const shaped = data && typeof data === "object" && !Array.isArray(data) && isStamps(data.runs) && isStamps(data.walls)
      && (data.paused === undefined || typeof data.paused === "boolean");
    if (shaped) return { runs: data.runs, walls: data.walls, paused: data.paused === true };
  } catch {
    // fall through: unreadable
  }
  return { runs: [], walls: [], paused: false, invalid: true };
}

export function saveState(path, state) {
  const temp = `${path}.tmp`;
  writeFileSync(temp, JSON.stringify(state), { mode: 0o600 });
  renameSync(temp, path);
}

const recent = (stamps, now) => stamps.filter((t) => now - t < DAY_MS);

export function refusal(state, now) {
  if (state.invalid) return "The state file is unreadable or has an unexpected shape; fix or delete it (deleting resets the limits).";
  if (state.paused || recent(state.walls, now).length >= WALLS_BEFORE_PAUSE) {
    return "LinkedIn showed walls three times within 24 hours; this source is paused until you delete the state file.";
  }
  if (recent(state.runs, now).length >= MAX_RUNS_PER_DAY) return "At most 2 runs per 24 hours; try again later.";
  return null;
}

export const withRun = (state, now) => ({ ...state, runs: [...recent(state.runs, now), now] });
export function withWall(state, now) {
  const walls = [...recent(state.walls, now), now];
  return { ...state, walls, paused: state.paused === true || walls.length >= WALLS_BEFORE_PAUSE };
}
