// Pacing for every request to LinkedIn: a random wait of 8 to 15 seconds between any two requests (design values
// from the local-first browser-sources options analysis, not documented site norms). The clock and the random
// source are injectable so tests run without waiting.

export const MIN_DELAY_MS = 8000;
export const MAX_DELAY_MS = 15000;

export function jitterDelay(rng = Math.random) {
  const raw = Number(rng());
  const unit = Math.min(Math.max(Number.isFinite(raw) ? raw : 0, 0), 0.999999);
  return MIN_DELAY_MS + Math.floor(unit * (MAX_DELAY_MS - MIN_DELAY_MS + 1));
}

export class Pacer {
  constructor({ sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)), rng = Math.random } = {}) {
    this.sleep = sleep;
    this.rng = rng;
    this.requests = 0;
  }

  /** Call before every request: the first goes out at once, each later one waits 8-15 s after the previous. */
  async beforeRequest() {
    if (this.requests > 0) await this.sleep(jitterDelay(this.rng));
    this.requests += 1;
  }
}
