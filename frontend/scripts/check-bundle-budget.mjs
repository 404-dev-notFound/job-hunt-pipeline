// Bundle budget (UI design brief 8.2): initial route JS + CSS <= 150 KB gzip, charts chunk <= 60 KB gzip.
// "Initial" = the entry chunk, the Today route chunk and everything they import statically.
import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { gzipSync } from "node:zlib";

export const INITIAL_BUDGET_KB = 150;
export const CHARTS_BUDGET_KB = 60;

const dist = resolve(process.argv[2] ?? "dist");
const assets = join(dist, "assets");
const files = readdirSync(assets);
const gz = (name) => gzipSync(readFileSync(join(assets, name))).length;

function closure(roots) {
  const seen = new Set();
  const queue = [...roots];
  while (queue.length > 0) {
    const name = queue.pop();
    if (!name || seen.has(name)) continue;
    seen.add(name);
    if (!name.endsWith(".js")) continue;
    const source = readFileSync(join(assets, name), "utf8");
    for (const match of source.matchAll(/(?:^|[;}])\s*(?:import|export)[^;"'`]*?from\s*["'`]\.\/([^"'`]+\.js)["'`]/g)) queue.push(match[1]);
    for (const match of source.matchAll(/import\s*["'`]\.\/([^"'`]+\.js)["'`]/g)) queue.push(match[1]);
  }
  return seen;
}

const html = readFileSync(join(dist, "index.html"), "utf8");
const entry = [...html.matchAll(/assets\/([^"']+\.(?:js|css))/g)].map((m) => m[1]);
const today = files.filter((f) => f.startsWith("TodayPage-"));
const initial = closure([...entry, ...today]);
const charts = closure(files.filter((f) => f.startsWith("FunnelView-")));
for (const name of initial) charts.delete(name);

const kb = (bytes) => bytes / 1024;
const initialKb = kb([...initial].reduce((n, f) => n + gz(f), 0));
const chartsKb = kb([...charts].reduce((n, f) => n + gz(f), 0));
process.stdout.write(`bundle: initial ${initialKb.toFixed(1)} KB gzip (budget ${INITIAL_BUDGET_KB}), charts ${chartsKb.toFixed(1)} KB gzip (budget ${CHARTS_BUDGET_KB})\n`);
if (initialKb > INITIAL_BUDGET_KB || chartsKb > CHARTS_BUDGET_KB) {
  process.stderr.write("bundle: over budget\n");
  process.exit(1);
}
