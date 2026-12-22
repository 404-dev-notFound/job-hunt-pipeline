import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { parseHTML } from "linkedom";
import { existsSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { extensionIdFromKey, readPublicKeyBase64 } from "../tools/extension-id.mjs";
import { MARKER, pack } from "../tools/pack.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const manifest = JSON.parse(readFileSync(join(root, "manifest.json"), "utf8"));
const SHIPPED = ["popup.html", "popup.js", "popup.css", "src"];

function files(path) {
  const full = join(root, path);
  return statSync(full).isDirectory() ? readdirSync(full).flatMap((name) => files(join(path, name))) : [path];
}
const shipped = SHIPPED.flatMap(files);

test("the extension id is stable and derived from the committed public key", () => {
  assert.equal(manifest.key, undefined, "the key is injected by tools/pack.mjs, not committed in the manifest");
  assert.match(extensionIdFromKey(readPublicKeyBase64()), /^[a-p]{32}$/);
  assert.equal(extensionIdFromKey(readPublicKeyBase64()), "hogeicidbjdfgomkbbgefmkfeedfdpdn");
  assert.ok(!readFileSync(join(root, "public-key.pem"), "utf8").includes("PRIVATE"));
});

test("pack builds a loadable folder with the key injected and the same permissions", () => {
  const out = join(mkdtempSync(join(tmpdir(), "jhp-ext-")), "build");
  assert.equal(pack(out), "hogeicidbjdfgomkbbgefmkfeedfdpdn");
  const packed = JSON.parse(readFileSync(join(out, "manifest.json"), "utf8"));
  assert.equal(packed.key, readPublicKeyBase64());
  assert.deepEqual({ ...packed, key: undefined }, { ...manifest, key: undefined });
  for (const name of ["popup.html", "popup.js", "src/capture.js", "src/adapters.js"]) assert.ok(readFileSync(join(out, name)).length > 0);
});

test("the popup is a plain page: bundled script and style only, no inline code, no remote resources", () => {
  const { document } = parseHTML(readFileSync(join(root, "popup.html"), "utf8"));
  assert.equal(manifest.action.default_popup, "popup.html");
  const scripts = [...document.querySelectorAll("script")];
  assert.equal(scripts.length, 1);
  assert.equal(scripts[0].getAttribute("src"), "popup.js");
  assert.equal(scripts[0].getAttribute("type"), "module");
  assert.equal(scripts[0].textContent.trim(), "", "no inline script body");
  for (const element of document.querySelectorAll("*")) {
    for (const attribute of element.getAttributeNames()) {
      assert.ok(!attribute.toLowerCase().startsWith("on"), `inline event handler ${attribute}`);
      if (["src", "href", "action", "data"].includes(attribute.toLowerCase())) {
        assert.ok(!/^(?:[a-z][a-z0-9+.-]*:)?\/\//i.test(element.getAttribute(attribute)), `remote resource in ${attribute}`);
      }
    }
  }
});

test("shipped code has no remote code, eval, dynamic HTML, cookies or foreign hosts", () => {
  for (const path of shipped.filter((p) => /\.(js|html)$/.test(p))) {
    const text = readFileSync(join(root, path), "utf8");
    assert.ok(!/\beval\s*\(|new Function\s*\(|importScripts|innerHTML|outerHTML|insertAdjacentHTML|document\.write/.test(text), `${path}: dynamic code or HTML`);
    assert.ok(!/chrome\.(cookies|debugger|webRequest|history|downloads)/.test(text), `${path}: forbidden API`);
    const urls = [...text.matchAll(/https?:\/\/[^\s"'`)]+/g)].map((m) => m[0]);
    for (const url of urls) {
      const allowed = url.startsWith("http://127.0.0.1:8765") || /(?:schema\.org|w3\.org)/.test(url) || url.includes("example.") || /linkedin|indeed|wellfound|hiring/.test(url);
      assert.ok(allowed, `${path}: unexpected URL ${url}`);
    }
  }
});

test("only the local app is ever contacted", () => {
  const api = readFileSync(join(root, "src/api.js"), "utf8");
  assert.equal([...api.matchAll(/fetchFn\(/g)].length, 1);
  assert.ok(api.includes('APP_ORIGIN = "http://127.0.0.1:8765"'));
  assert.ok(!readFileSync(join(root, "popup.js"), "utf8").includes("XMLHttpRequest"));
});

test("storage holds the token only in chrome.storage.local, never sync", () => {
  const popup = readFileSync(join(root, "popup.js"), "utf8");
  assert.ok(popup.includes("chrome.storage.local") && !popup.includes("chrome.storage.sync"));
});

test("pack refuses to delete a folder it did not make", () => {
  const base = mkdtempSync(join(tmpdir(), "jhp-ext-safe-"));
  const precious = join(base, "precious");
  mkdirSync(precious);
  writeFileSync(join(precious, "thesis.txt"), "do not delete");
  assert.throws(() => pack(precious), /refusing to replace/);
  assert.ok(existsSync(join(precious, "thesis.txt")), "the folder is untouched");
  assert.throws(() => pack(base), /refusing to replace/, "a parent of a non-empty folder");
  assert.throws(() => pack(root), /refusing to replace/, "the extension sources");
  assert.throws(() => pack(join(root, "..")), /refusing to replace/, "a folder that contains the sources");
  const file = join(base, "afile");
  writeFileSync(file, "x");
  assert.throws(() => pack(file), /not a folder/);
  assert.ok(existsSync(file));
});

test("pack replaces its own earlier output and fills a new or empty folder", () => {
  const base = mkdtempSync(join(tmpdir(), "jhp-ext-ok-"));
  const out = join(base, "build");
  assert.equal(pack(out), "hogeicidbjdfgomkbbgefmkfeedfdpdn");
  assert.ok(existsSync(join(out, MARKER)));
  writeFileSync(join(out, "stale.txt"), "old");
  pack(out);
  assert.ok(!existsSync(join(out, "stale.txt")), "stale files from an earlier build are gone");
  const empty = join(base, "empty");
  mkdirSync(empty);
  pack(empty);
  assert.ok(existsSync(join(empty, "manifest.json")));
});
