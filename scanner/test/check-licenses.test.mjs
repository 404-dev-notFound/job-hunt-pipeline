import { test } from "node:test";
import assert from "node:assert/strict";
import { licenseAllowed, violations } from "../tools/check-licenses.mjs";

test("permissive licenses and OR-expressions pass", () => {
  assert.equal(licenseAllowed("MIT"), true);
  assert.equal(licenseAllowed("(MIT OR Apache-2.0)"), true);
});

test("copyleft, unknown and missing licenses fail", () => {
  assert.equal(licenseAllowed("GPL-3.0-only"), false);
  assert.equal(licenseAllowed("MIT OR GPL-3.0-only"), false);
  assert.equal(licenseAllowed(undefined), false);
  assert.equal(licenseAllowed(""), false);
});

test("violations lists offending packages and skips the root", () => {
  const lock = {
    packages: {
      "": { license: "SEE LICENSE" },
      "node_modules/good": { license: "ISC" },
      "node_modules/bad": { license: "AGPL-3.0" },
      "node_modules/none": {},
    },
  };
  assert.deepEqual(violations(lock), ["node_modules/bad: AGPL-3.0", "node_modules/none: no license"]);
});
