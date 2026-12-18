import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const manifest = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url), "utf8"));
const FORBIDDEN_PERMISSIONS = ["debugger", "cookies", "webRequest", "webRequestBlocking", "history", "tabs", "<all_urls>",
  "nativeMessaging", "proxy", "management", "downloads", "clipboardRead"];

test("manifest is MV3", () => {
  assert.equal(manifest.manifest_version, 3);
});

const ALLOWED_PERMISSIONS = ["activeTab", "scripting", "storage"];
const FORBIDDEN_KEYS = ["content_scripts", "externally_connectable", "web_accessible_resources", "background",
  "optional_permissions", "optional_host_permissions", "declarative_net_request", "chrome_url_overrides", "update_url"];

test("permissions are exactly the allow-list", () => {
  assert.deepEqual([...manifest.permissions].sort(), [...ALLOWED_PERMISSIONS].sort());
  for (const permission of manifest.permissions) {
    assert.ok(!FORBIDDEN_PERMISSIONS.includes(permission), `forbidden permission ${permission}`);
  }
});

test("no always-on page access, external messaging or exposed resources", () => {
  for (const key of FORBIDDEN_KEYS) {
    assert.equal(manifest[key], undefined, `manifest must not declare ${key}`);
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
