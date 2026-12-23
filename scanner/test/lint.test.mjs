import { test } from "node:test";
import assert from "node:assert/strict";
import { lintFile, run } from "../tools/lint.mjs";

test("lint: the package is clean", () => {
  assert.deepEqual(run(), []);
});

test("lint: shipped code may not spawn, eval, write, read env or disable TLS verification", () => {
  const bad = (code) => lintFile("lib/x.mjs", code, { shipped: true });
  assert.equal(bad('import { spawn } from "node:child_process";').length, 1);
  assert.equal(bad("eval('1')").length, 1);
  assert.equal(bad("new Function('return 1')").length, 1);
  assert.equal(bad("fs.writeFileSync('a', 'b')").length, 1);
  assert.equal(bad("const t = { rejectUnauthorized: false };").length, 1);
  assert.equal(bad("const v = process.env.X;").length, 1);
  assert.equal(bad("// child_process in a comment is fine\nconst a = 1;").length, 0);
  assert.equal(lintFile("tools/x.mjs", "eval('1')", { shipped: false }).length, 0);
});

test("lint: suppression comments are rejected everywhere", () => {
  assert.equal(lintFile("lib/x.mjs", "// eslint-disable-next-line x\n", { shipped: true }).length, 1);
  assert.equal(lintFile("test/x.mjs", "// @ts-ignore\n", { shipped: false }).length, 1);
});

test("lint: the service reads its token file only (process.env is allowed in service.mjs alone)", () => {
  assert.equal(lintFile("service.mjs", "const x = process.env.A;", { shipped: true }).length, 0);
});

test("lint: shipped code other than the transport may not build a loosened transport", () => {
  assert.equal(lintFile("lib/scan.mjs", "import { buildTransport } from './transport.mjs';", { shipped: true }).length, 1);
  assert.equal(lintFile("lib/transport.mjs", "export function buildTransport() {}", { shipped: true }).length, 0);
  assert.equal(lintFile("test/helpers/x.mjs", "buildTransport()", { shipped: false }).length, 0);
});

test("lint: tag-stripping regexes and lazy any-character quantifiers are refused in shipped code", () => {
  const bad = (code, file = "lib/x.mjs") => lintFile(file, code, { shipped: true });
  assert.equal(bad("s.replace(/<[^>]*>/g, ' ')").length, 1);
  assert.equal(bad("s.replace(/<[^>]+>/g, '')").length, 1);
  assert.equal(bad("const m = s.match(/<a>([\\s\\S]*?)<\\/a>/);").length, 1);
  assert.equal(bad("const m = s.match(/<!--.*?-->/);").length, 1);
  assert.equal(bad("// a comment may mention /<[^>]*>/ freely\nconst a = 1;").length, 0);
  assert.equal(bad("const m = s.match(/<a[^>]*href=\"x\"[^>]*>/);", "vendor/providers/avature.mjs").length, 1, "no per-file allow-list exists");
  assert.equal(bad("const m = s.match(/<a\\b[^>]+>/);").length, 1);
  assert.equal(lintFile("test/x.mjs", "s.replace(/<[^>]*>/g, '')", { shipped: false }).length, 0);
});
