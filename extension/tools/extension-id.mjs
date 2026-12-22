// Stable extension id. Chrome derives it from the public key placed in the manifest as `key`; that key lives in
// public-key.pem (public, safe to commit) and is injected into the manifest only by tools/pack.mjs, so no
// key-shaped value sits in a tracked JSON file where secret scanners would flag it.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

export function pemToBase64(pem) {
  return pem.replace(/-----(?:BEGIN|END) PUBLIC KEY-----/g, "").replace(/\s+/g, "");
}

export function readPublicKeyBase64() {
  return pemToBase64(readFileSync(new URL("../public-key.pem", import.meta.url), "utf8"));
}

export function extensionIdFromKey(base64Key) {
  const digest = createHash("sha256").update(Buffer.from(base64Key, "base64")).digest("hex").slice(0, 32);
  return [...digest].map((c) => String.fromCharCode("a".charCodeAt(0) + parseInt(c, 16))).join("");
}

if (process.argv[1] && process.argv[1].endsWith("extension-id.mjs")) {
  console.log(extensionIdFromKey(readPublicKeyBase64()));
}
