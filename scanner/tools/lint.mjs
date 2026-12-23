// Lint for the scanner package, no third-party tooling. Run by `npm test` and `npm run lint`.
//   1. every .mjs/.js file parses (node --check);
//   2. no suppression comments anywhere (eslint-disable, @ts-ignore, nosec, codeql[...]);
//   3. the shipped code (service.mjs, lib/, vendor/) never spawns processes, evals code, writes files,
//      reads the environment (service.mjs excepted) or turns TLS verification off.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const SKIP = new Set(["node_modules", ".git"]);
const SHIPPED = ["service.mjs", "lib", "vendor"];

const SUPPRESSION = /eslint-disable|@ts-ignore|@ts-expect-error|@ts-nocheck|\bnosec\b|codeql\[|\bnoqa\b/;
const FORBIDDEN_IN_SHIPPED = [
  [/\bchild_process\b/, "spawns processes"],
  [/\beval\s*\(/, "uses eval"],
  [/\bnew Function\s*\(/, "uses the Function constructor"],
  [/\b(?:writeFile|writeFileSync|appendFile|appendFileSync|createWriteStream|unlink|unlinkSync|rmSync|mkdirSync)\b/, "writes to the filesystem"],
  [/rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED/, "disables TLS verification"],
  [/\bprocess\.env\b/, "reads the environment"],
  [/\bplaywright\b|\bpuppeteer\b/i, "pulls in a browser driver"],
  [/\bbuildTransport\b/, "builds a transport with a loosened policy (test helpers only)"],
];

export function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (SKIP.has(name)) continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (/\.(?:mjs|js)$/.test(name)) out.push(full);
  }
  return out;
}

// Regexes that go quadratic or cubic on hostile markup froze the scanner's only event loop in review. Shipped code
// reads untrusted text through lib/safe-html.mjs (linear tag walking), never through a regex with a quantified
// "not >" class (`<a[^>]*href=...`, `<[^>]*>`) or a lazy any-character quantifier (`[\s\S]*?`, `.*?`). There is no
// allow-list: a legitimate non-HTML regex that trips this is rewritten.
const QUADRATIC_PRONE = [
  [/\[\^>\][*+]/, "regex with a quantified [^>] class (tag matching over untrusted markup: use lib/safe-html.mjs)"],
  [/\[\\s\\S\]\*\?|\[\\s\\S\]\+\?|\.\*\?|\.\+\?/, "lazy any-character quantifier (quadratic on hostile input)"],
];

const stripComments = (text) => text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1");

/** @returns {string[]} problems */
export function lintFile(file, text, { shipped }) {
  const problems = [];
  if (!/(?:^|\/)lint(?:\.test)?\.mjs$/.test(file) && SUPPRESSION.test(text)) problems.push(`${file}: suppression comment`);
  if (shipped) {
    const code = stripComments(text);
    for (const [re, why] of FORBIDDEN_IN_SHIPPED) {
      if (file.endsWith("service.mjs") && why === "reads the environment") continue;
      if (file.endsWith("lib/transport.mjs") && why.startsWith("builds a transport")) continue;
      if (re.test(code)) problems.push(`${file}: ${why}`);
    }
    for (const [re, why] of QUADRATIC_PRONE) if (re.test(code)) problems.push(`${file}: ${why}`);
  }
  return problems;
}

export function run() {
  const problems = [];
  for (const file of walk(ROOT)) {
    const rel = relative(ROOT, file).split(sep).join("/");
    const check = spawnSync(process.execPath, ["--check", file], { encoding: "utf8" });
    if (check.status !== 0) problems.push(`${rel}: ${String(check.stderr).split("\n").slice(0, 3).join(" ")}`);
    const shipped = SHIPPED.some((s) => rel === s || rel.startsWith(`${s}/`));
    problems.push(...lintFile(rel, readFileSync(file, "utf8"), { shipped }));
  }
  return problems;
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  const problems = run();
  for (const p of problems) console.error(p);
  process.exitCode = problems.length ? 1 : 0;
}
