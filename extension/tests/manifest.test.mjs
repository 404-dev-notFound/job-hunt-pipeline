import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const manifest = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url), "utf8"));
const FORBIDDEN_PERMISSIONS = ["debugger", "cookies", "webRequest", "webRequestBlocking", "history", "tabs", "<all_urls>",
  "nativeMessaging", "proxy", "management", "downloads", "clipboardRead"];

test("manifest is MV3", () => {
  assert.equal(manifest.manifest_version, 3);
});

test("no powerful or browsing-data permissions", () => {
  for (const permission of [...manifest.permissions, ...(manifest.optional_permissions ?? [])]) {
    assert.ok(!FORBIDDEN_PERMISSIONS.includes(permission), `forbidden permission ${permission}`);
  }
});

test("host access is the local app only", () => {
  assert.deepEqual(manifest.host_permissions, ["http://127.0.0.1:8765/*"]);
  assert.equal(manifest.optional_host_permissions, undefined);
});

test("extension pages run only bundled scripts", () => {
  const csp = manifest.content_security_policy.extension_pages;
  assert.match(csp, /script-src 'self'/);
  assert.doesNotMatch(csp, /unsafe-eval|https?:/);
});
