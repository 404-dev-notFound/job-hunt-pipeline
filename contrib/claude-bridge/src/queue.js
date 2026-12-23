// One job at a time, a small number waiting. A request that does not fit is refused at once (never buffered).
export class QueueFullError extends Error {
  constructor() {
    super("bridge is busy");
    this.name = "QueueFullError";
  }
}

export class SerialQueue {
  #tail = Promise.resolve();
  #pending = 0; // running + waiting
  #maxQueued;

  constructor(maxQueued) {
    this.#maxQueued = maxQueued;
  }

  get pending() {
    return this.#pending;
  }

  /** @template T @param {() => Promise<T>} job @returns {Promise<T>} */
  run(job) {
    if (this.#pending > this.#maxQueued) throw new QueueFullError();
    this.#pending += 1;
    const result = this.#tail.then(job);
    const settled = result.then(
      () => undefined,
      () => undefined,
    );
    this.#tail = settled;
    settled.then(() => {
      this.#pending -= 1;
    });
    return result;
  }
}
