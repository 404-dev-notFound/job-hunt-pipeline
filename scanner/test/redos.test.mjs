// Regression: hostile markup must never cost more than linear time. Each input is 2 MiB (the transport's body cap)
// and every entry point that takes untrusted text has to finish quickly, because one slow regex freezes the only
// event loop (timeouts, abort timers and /healthz included).
import { test } from "node:test";
import assert from "node:assert/strict";
import { INPUTS, CASES } from "./helpers/redos-cases.mjs";

const BUDGET_MS = 1500; // generous for slow CI: a quadratic scan needs seconds to minutes at this size

for (const [name, fn] of CASES) {
  for (const [label, input] of Object.entries(INPUTS)) {
    test(`redos: ${name} stays linear on ${label} (2 MiB)`, () => {
      const t0 = performance.now();
      fn(input);
      const took = performance.now() - t0;
      assert.ok(took < BUDGET_MS, `${name}(${label}) took ${Math.round(took)} ms`);
    });
  }
}
