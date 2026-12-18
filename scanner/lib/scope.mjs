// Per-scan async scope shared by the transport and the vendored retry helpers:
// { signal?: AbortSignal, onHit?: (hit) => void }.
import { AsyncLocalStorage } from "node:async_hooks";

export const scope = new AsyncLocalStorage();
export const currentAbortSignal = () => scope.getStore()?.signal ?? null;
