// Builds the folder to "Load unpacked": the shipped files plus the manifest with the public key injected, so the
// extension id is the same on every machine. Usage: node tools/pack.mjs [outDir]   (default: build/)
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { isAbsolute, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { extensionIdFromKey, readPublicKeyBase64 } from "./extension-id.mjs";

export const SHIPPED = ["popup.html", "popup.js", "popup.css", "src"];

export const MARKER = ".jhp-extension-build";

// The output folder is deleted and rebuilt, so it may only be one this tool made (it holds MARKER), an empty
// folder, or a folder that does not exist yet. Anything else (your home folder, the source tree, a typo) is refused.
export function assertSafeOutDir(outDir, root) {
  const target = resolve(outDir);
  if (!existsSync(target)) return target;
  if (!statSync(target).isDirectory()) throw new Error(`refusing to replace ${target}: it is not a folder`);
  const fromTarget = relative(target, resolve(root));
  if (!fromTarget.startsWith("..") && !isAbsolute(fromTarget)) {
    throw new Error(`refusing to replace ${target}: it is, or contains, the extension sources`);
  }
  if (readdirSync(target).length === 0 || existsSync(join(target, MARKER))) return target;
  throw new Error(`refusing to replace ${target}: it is not empty and was not made by tools/pack.mjs (no ${MARKER} file)`);
}

export function pack(outDir) {
  const root = fileURLToPath(new URL("..", import.meta.url));
  const target = assertSafeOutDir(outDir, root);
  rmSync(target, { recursive: true, force: true });
  mkdirSync(target, { recursive: true });
  writeFileSync(join(target, MARKER), "built by tools/pack.mjs; safe to delete and rebuild\n");
  outDir = target;
  for (const name of SHIPPED) cpSync(join(root, name), join(outDir, name), { recursive: true });
  const manifest = JSON.parse(readFileSync(join(root, "manifest.json"), "utf8"));
  const key = readPublicKeyBase64();
  writeFileSync(join(outDir, "manifest.json"), JSON.stringify({ ...manifest, key }, null, 2) + "\n");
  return extensionIdFromKey(key);
}

if (process.argv[1] && process.argv[1].endsWith("pack.mjs")) {
  const out = process.argv[2] ?? fileURLToPath(new URL("../build", import.meta.url));
  try {
    console.log(`packed to ${out}; extension id ${pack(out)}`);
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
