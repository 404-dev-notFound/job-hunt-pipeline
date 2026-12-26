// A local server whose /limited path answers 429 with the Retry-After the test sets.
import { createServer } from "node:http";
import { localTransport } from "./local-transport.mjs";

export { localTransport };

export async function withServer(run) {
  const state = { requests: 0, retryAfter: undefined };
  const server = createServer((req, res) => {
    state.requests++;
    const limited = req.url === "/limited";
    res.writeHead(limited ? 429 : 200, { "content-type": "text/plain", ...(limited && state.retryAfter ? { "retry-after": state.retryAfter } : {}) });
    res.end("x");
  });
  await new Promise((resolve) => { server.listen(0, "127.0.0.1", resolve); });
  try {
    await run({ base: `http://127.0.0.1:${server.address().port}`, state });
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => { server.close(resolve); });
  }
}
