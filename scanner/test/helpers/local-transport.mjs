// Test-only: a transport that may talk to a local http server (loopback, plain http, any port).
// Production code cannot build one: the service only calls createTransport (strict policy).
import { buildTransport } from "../../lib/transport.mjs";

export const localTransport = (options = {}) => buildTransport({ minIntervalMs: 0, ...options }, { allowLoopback: true, allowHttp: true });
