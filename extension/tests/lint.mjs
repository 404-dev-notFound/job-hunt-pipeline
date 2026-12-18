// Dependency-free lint for the extension: every JSON file parses and every script passes `node --check`.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, dirname, extname } from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const skip = new Set(["node_modules", ".git"]);
const failures = [];

function walk(dir) {
  for (const name of readdirSync(dir)) {
    if (skip.has(name)) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      walk(path);
    } else if (extname(name) === ".json") {
      try {
        JSON.parse(readFileSync(path, "utf8"));
      } catch (error) {
        failures.push(`${path}: ${error.message}`);
      }
    } else if ([".js", ".mjs"].includes(extname(name))) {
      try {
        execFileSync(process.execPath, ["--check", path], { stdio: "pipe" });
      } catch (error) {
        failures.push(`${path}: ${String(error.stderr ?? error.message).trim()}`);
      }
    }
  }
}

walk(root);
for (const line of failures) console.error(line);
process.exitCode = failures.length ? 1 : 0;
