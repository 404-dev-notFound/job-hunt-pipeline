import { test } from "node:test";
import assert from "node:assert/strict";
import { Pacer, jitterDelay, MIN_DELAY_MS, MAX_DELAY_MS } from "../src/pacing.js";

test("pacing_min_8s: every wait is between 8 and 15 seconds, whatever the random source returns", () => {
  assert.equal(MIN_DELAY_MS, 8000);
  assert.equal(MAX_DELAY_MS, 15000);
  for (const r of [0, 0.0001, 0.5, 0.999999, 1, 5, -1, Number.NaN]) {
    const delay = jitterDelay(() => r);
    assert.ok(delay >= 8000 && delay <= 15000, `${r} -> ${delay}`);
  }
  let seed = 7;
  const lcg = () => ((seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296);
  for (let i = 0; i < 1000; i++) {
    const d = jitterDelay(lcg);
    assert.ok(d >= 8000 && d <= 15000);
  }
});

test("the first request goes out at once, every later one waits", async () => {
  const sleeps = [];
  const pacer = new Pacer({ sleep: async (ms) => sleeps.push(ms), rng: () => 0 });
  await pacer.beforeRequest();
  assert.deepEqual(sleeps, []);
  await pacer.beforeRequest();
  await pacer.beforeRequest();
  assert.deepEqual(sleeps, [8000, 8000]);
});
