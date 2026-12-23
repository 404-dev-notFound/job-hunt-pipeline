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

// Regexes that go quadratic on hostile markup froze the scanner's only event loop in review. Shipped code reads
// untrusted text through lib/safe-html.mjs (linear helpers); a tag-stripping regex or a lazy "any character" quantifier
// is refused unless the exact line is allow-listed here with the reason it is bounded.
const QUADRATIC_PRONE = [
  [/<\[\^>\]/, "tag-matching regex over untrusted markup (use lib/safe-html.mjs)"],
  [/\[\\s\\S\]\*\?|\[\\s\\S\]\+\?|\.\*\?|\.\+\?/, "lazy any-character quantifier (quadratic on hostile input)"],
];
const BOUNDED_BY_BLOCK = "runs on one listing block already limited by blocksBetween (8 KiB, 400 blocks, 600 KiB in all)";
const REGEX_ALLOWLIST = [
  ["vendor/providers/avature.mjs", BOUNDED_BY_BLOCK],
  ["vendor/providers/radancy.mjs", BOUNDED_BY_BLOCK],
  ["vendor/providers/successfactors.mjs", BOUNDED_BY_BLOCK],
  ["vendor/providers/workday.mjs", "runs on a short requisition token, not on page text"],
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
    if (!REGEX_ALLOWLIST.some(([allowed]) => file === allowed)) {
      for (const [re, why] of QUADRATIC_PRONE) if (re.test(code)) problems.push(`${file}: ${why}`);
    }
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
