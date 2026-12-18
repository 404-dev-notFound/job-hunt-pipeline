// Builds the folder to "Load unpacked": the shipped files plus the manifest with the public key injected, so the
// extension id is the same on every machine. Usage: node tools/pack.mjs [outDir]   (default: build/)
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { extensionIdFromKey, readPublicKeyBase64 } from "./extension-id.mjs";

export const SHIPPED = ["popup.html", "popup.js", "popup.css", "src"];

export function pack(outDir) {
  const root = fileURLToPath(new URL("..", import.meta.url));
  rmSync(outDir, { recursive: true, force: true });
  mkdirSync(outDir, { recursive: true });
  for (const name of SHIPPED) cpSync(join(root, name), join(outDir, name), { recursive: true });
  const manifest = JSON.parse(readFileSync(join(root, "manifest.json"), "utf8"));
  const key = readPublicKeyBase64();
  writeFileSync(join(outDir, "manifest.json"), JSON.stringify({ ...manifest, key }, null, 2) + "\n");
  return extensionIdFromKey(key);
}

if (process.argv[1] && process.argv[1].endsWith("pack.mjs")) {
  const out = process.argv[2] ?? fileURLToPath(new URL("../build", import.meta.url));
  console.log(`packed to ${out}; extension id ${pack(out)}`);
}
