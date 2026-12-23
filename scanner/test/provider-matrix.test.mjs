// Provider matrix (regression for the ReDoS blockers): for EVERY provider in vendor/providers, each string field of its
// canned response is replaced in turn by each hostile shape at 200 KB (and a smaller set at 2 MiB), and the provider's
// fetch() plus the contract mapping must finish quickly. A new provider is covered automatically: the test enumerates
// the loaded registry and fails if a provider has no fixture.
import { test } from "node:test";
import assert from "node:assert/strict";
import { Worker } from "node:worker_threads";
import { fileURLToPath } from "node:url";

const WORKER = fileURLToPath(new URL("./helpers/matrix-worker.mjs", import.meta.url));
const LIMIT_MS = 15_000;

function startWorker() {
  const w = new Worker(WORKER);
  w.on("error", () => {});
  return w;
}

function ask(state, message, limitMs = LIMIT_MS) {
  return new Promise((resolve) => {
    const timer = setTimeout(async () => {
      await state.worker.terminate();
      state.worker = startWorker();
      resolve({ ms: Infinity, result: "killed" });
    }, limitMs);
    state.worker.once("message", (value) => { clearTimeout(timer); resolve(value); });
    state.worker.postMessage(message);
  });
}

async function sweep(n, shapes, budgetMs) {
  const state = { worker: startWorker() };
  const listing = await ask(state, { list: true });
  const slow = [];
  let runs = 0;
  for (const id of listing.ids) {
    assert.ok(listing.keys[id], `provider ${id} has no fixture in test/fixtures/providers.mjs: add one`);
    for (const key of listing.keys[id]) {
      for (const shape of shapes ?? listing.shapes) {
        const out = await ask(state, { id, key, shape, n });
        runs++;
        if (!(out.ms < budgetMs)) slow.push(`${id}.${key} ${shape} ${out.ms === Infinity ? `>${LIMIT_MS}` : Math.round(out.ms)} ms`);
      }
    }
  }
  await state.worker.terminate();
  return { slow, runs };
}

async function blockSweep(n, budgetMs) {
  const { BLOCK_SHAPES } = await import("./fixtures/block-shapes.mjs");
  const state = { worker: startWorker() };
  const listing = await ask(state, { list: true });
  const slow = [];
  let runs = 0;
  for (const id of listing.ids) {
    const shapes = BLOCK_SHAPES[id];
    assert.ok(Array.isArray(shapes) && shapes.length > 0, `provider ${id} must declare blockShapes in test/fixtures/block-shapes.mjs`);
    for (const [block, { key }] of shapes.entries()) {
      const out = await ask(state, { id, key, block, n });
      runs++;
      if (!(out.ms < budgetMs)) slow.push(`${id} block#${block} ${out.ms === Infinity ? `>${LIMIT_MS}` : Math.round(out.ms)} ms`);
    }
  }
  await state.worker.terminate();
  return { slow, runs };
}

test("provider matrix: per-provider hostile block shapes (cards, tiles, items) stay fast at 200 KB and 2 MiB", { timeout: 600_000 }, async () => {
  const small = await blockSweep(200 * 1024, 500);
  assert.deepEqual(small.slow, []);
  const big = await blockSweep(2 * 1024 * 1024, 2500);
  assert.deepEqual(big.slow, []);
  assert.ok(small.runs >= 30, `only ${small.runs} block runs`);
});

test("provider matrix: every field of every provider stays fast on hostile 200 KB values", { timeout: 600_000 }, async () => {
  const { slow, runs } = await sweep(200 * 1024, null, 500);
  assert.ok(runs > 500, `only ${runs} runs`);
  assert.deepEqual(slow, []);
});

test("provider matrix: every field of every provider stays fast on hostile 2 MiB values", { timeout: 600_000 }, async () => {
  const { slow } = await sweep(2 * 1024 * 1024, ["comment", "anchorSp", "lt", "item", "spaces"], 2500);
  assert.deepEqual(slow, []);
});
