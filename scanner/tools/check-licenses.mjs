// License allow-list check over package-lock.json (no third-party tool needed).
// Usage: node tools/check-licenses.mjs [path/to/package-lock.json]
// Fails when any installed package declares a license outside ALLOWED, or none at all.
// OR-expressions pass when every alternative is allowed (port plan 6.4).
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

export const ALLOWED = new Set([
  "MIT", "MIT-0", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD", "Unlicense", "CC0-1.0",
  "BlueOak-1.0.0", "Python-2.0", "Zlib", "MPL-2.0", "CC-BY-4.0",
]);

export function licenseAllowed(expression) {
  if (typeof expression !== "string" || expression.trim() === "") return false;
  const cleaned = expression.replace(/[()]/g, " ").trim();
  return cleaned.split(/\s+OR\s+/).every((part) => part.split(/\s+AND\s+/).every((id) => ALLOWED.has(id.trim())));
}

export function violations(lock) {
  const found = [];
  for (const [path, meta] of Object.entries(lock.packages ?? {})) {
    if (path === "" || meta.link) continue;
    if (!licenseAllowed(meta.license)) found.push(`${path}: ${meta.license ?? "no license"}`);
  }
  return found;
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  const lock = JSON.parse(readFileSync(process.argv[2] ?? "package-lock.json", "utf8"));
  const bad = violations(lock);
  for (const line of bad) console.error(`license not allowed: ${line}`);
  process.exitCode = bad.length ? 1 : 0;
}
