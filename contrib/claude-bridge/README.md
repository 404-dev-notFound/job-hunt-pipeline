# claude-bridge (EXPERIMENTAL, OFF BY DEFAULT)

Runs on the host, listens on 127.0.0.1 only, and answers the app's `POST /v1/complete` by running your own logged-in
`claude -p` with no tools, no MCP servers, no hooks, no plugins and a scrubbed environment. No dependencies. Node 22+.

Read `../../docs/CLAUDE_BRIDGE.md` first: it explains the risk, what is protected and how to start and remove it.

```
node src/cli.js            # prints the address and a one-time token
npm test                   # fake claude, no quota
JHP_CLAUDE_CLI_SMOKE=1 npm test            # one real tiny call
node scripts/prove-isolation.mjs --canary  # canary proof on this machine (uses a little quota)
```

| File | What it does |
|---|---|
| `src/server.js` | host, origin and token checks, size cap, routes, logging of counts only |
| `src/runner.js` | spawns `claude` (argv array, stdin, empty temp dir, timeout, tree kill, output cap) |
| `src/args.js` | the fixed flag list, each one checked against `claude --help` on 2.1.357 |
| `src/env.js` | the allow-list for the child's environment |
| `src/parse.js` | CLI JSON to the bridge answer, error kinds |
