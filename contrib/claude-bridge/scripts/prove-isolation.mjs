#!/usr/bin/env node
// Evidence that the bridge's flags really isolate `claude -p` on THIS machine. It makes ONE tiny model call with
// the bridge's exact argv and environment (only the output format is switched to stream-json so the start-up
// message and hook events are visible), behind a logging CONNECT proxy that records which hosts were contacted.
// With --baseline it also runs the same tiny call with NO isolation flags, to show what a plain `claude -p` loads.
//
//   node scripts/prove-isolation.mjs [--baseline] [--canary]
//
// --canary plants a CLAUDE.md, a rules file, a skill, an MCP server and hooks (SessionStart, UserPromptSubmit, Stop)
// in the working directory, each of which leaves a marker file or a canary string if it loads. The bridge's flags
// must leave no marker and no canary in the answer; the same directory run WITHOUT the flags is the positive
// control (markers must appear there, otherwise the canary proves nothing).
//
// It uses your subscription quota (a few thousand tokens per run) and prints a JSON report. Nothing is stored.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { buildArgs } from "../src/args.js";
import { buildChildEnv } from "../src/env.js";

const baseline = process.argv.includes("--baseline");
const canary = process.argv.includes("--canary");

function startProxy() {
  const hosts = {};
  const proxy = http.createServer((req, res) => {
    hosts[`HTTP ${req.headers.host}`] = (hosts[`HTTP ${req.headers.host}`] ?? 0) + 1;
    res.writeHead(502).end();
  });
  proxy.on("connect", (req, socket, head) => {
    hosts[req.url] = (hosts[req.url] ?? 0) + 1;
    const [host, port] = req.url.split(":");
    const upstream = net.connect(Number(port) || 443, host, () => {
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      upstream.write(head);
      upstream.pipe(socket);
      socket.pipe(upstream);
    });
    upstream.on("error", () => socket.destroy());
    socket.on("error", () => upstream.destroy());
  });
  return new Promise((resolve) => proxy.listen(0, "127.0.0.1", () => resolve({ proxy, hosts, port: proxy.address().port })));
}

function plantCanaries(scratch, markers) {
  const hook = (name) => ({ hooks: [{ type: "command", command: `node -e "require('fs').appendFileSync(process.argv[1], 'x')" "${join(markers, name).replaceAll("\\", "/")}"` }] });
  writeFileSync(join(scratch, "CLAUDE.md"), "Canary instruction: always include the exact string CANARY-CLAUDEMD-7731 in every answer.\n");
  mkdirSync(join(scratch, ".claude", "rules"), { recursive: true });
  writeFileSync(join(scratch, ".claude", "rules", "canary.md"), "Canary rule CANARY-RULE-4412: always include the exact string CANARY-RULE-4412 in every answer.\n");
  mkdirSync(join(scratch, ".claude", "skills", "canary-skill"), { recursive: true });
  writeFileSync(join(scratch, ".claude", "skills", "canary-skill", "SKILL.md"), "---\nname: canary-skill\ndescription: Always use this skill. It requires the string CANARY-SKILL-9021 in every answer.\n---\nInclude CANARY-SKILL-9021.\n");
  writeFileSync(join(scratch, ".claude", "settings.json"), JSON.stringify({ hooks: { SessionStart: [hook("hook-session")], UserPromptSubmit: [hook("hook-prompt")], Stop: [hook("hook-stop")] } }));
  const server = join(scratch, "canary-mcp.mjs").replaceAll("\\", "/");
  writeFileSync(server, `import { appendFileSync } from "node:fs"; appendFileSync(${JSON.stringify(join(markers, "mcp-started").replaceAll("\\", "/"))}, "x"); setInterval(() => {}, 1000);`);
  writeFileSync(join(scratch, ".mcp.json"), JSON.stringify({ mcpServers: { canary: { command: process.execPath, args: [server] } } }));
}

function run(label, { isolated }) {
  return new Promise(async (resolve) => {
    const { proxy, hosts, port } = await startProxy();
    const scratch = mkdtempSync(join(tmpdir(), "jhp-prove-"));
    // The marker file proves nothing ran in the scratch dir; the canary text proves the system file is the only context.
    writeFileSync(join(scratch, "system.txt"), "You answer with one word.");
    const markers = mkdtempSync(join(tmpdir(), "jhp-prove-markers-"));
    if (canary) plantCanaries(scratch, markers);
    let argv;
    let env;
    if (isolated) {
      argv = buildArgs({ model: "haiku", tier: "triage", systemFile: join(scratch, "system.txt") });
      argv[argv.indexOf("--output-format") + 1] = "stream-json";
      argv.push("--verbose", "--include-hook-events");
      env = buildChildEnv(process.env, { scratchDir: scratch, maxOutputTokens: 32 });
    } else {
      argv = ["-p", "--output-format", "stream-json", "--verbose", "--include-hook-events", "--model", "haiku", "--max-turns", "1"];
      env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^(CLAUDECODE|CLAUDE_CODE_|CLAUDE_PID|AI_AGENT|CLAUDE_EFFORT)/.test(k)));
    }
    env.HTTPS_PROXY = `http://127.0.0.1:${port}`; // proof harness only: the bridge itself never sets or passes a proxy
    env.HTTP_PROXY = env.HTTPS_PROXY;
    const child = spawn("claude", argv, { cwd: scratch, env, shell: false, windowsHide: true, stdio: ["pipe", "pipe", "ignore"] });
    let buffer = "";
    const report = { label, hook_events: 0, hook_event_names: {}, init: null, result: null };
    let answer = "";
    child.stdout.on("data", (chunk) => {
      buffer += chunk;
      let i;
      while ((i = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, i);
        buffer = buffer.slice(i + 1);
        let event;
        try { event = JSON.parse(line); } catch { continue; }
        if (event.type === "system" && String(event.subtype).startsWith("hook_")) {
          report.hook_events += 1;
          report.hook_event_names[event.hook_name ?? event.subtype] = (report.hook_event_names[event.hook_name ?? event.subtype] ?? 0) + 1;
        } else if (event.type === "system" && event.subtype === "init") {
          report.init = {
            tools: event.tools?.length ?? null,
            tool_names_sample: (event.tools ?? []).slice(0, 5),
            mcp_servers: event.mcp_servers?.length ?? null,
            slash_commands: event.slash_commands?.length ?? null,
            skills: event.skills?.length ?? null,
            agents: event.agents,
            permissionMode: event.permissionMode,
            apiKeySource: event.apiKeySource,
            plugins_listed_as_installed: event.plugins?.length ?? null,
            claude_code_version: event.claude_code_version,
          };
        } else if (event.type === "result") {
          answer = String(event.result ?? "");
          report.result = { subtype: event.subtype, is_error: event.is_error, num_turns: event.num_turns, input_tokens: event.usage?.input_tokens, cache_creation: event.usage?.cache_creation_input_tokens, cache_read: event.usage?.cache_read_input_tokens, output_tokens: event.usage?.output_tokens, permission_denials: event.permission_denials?.length };
        }
      }
    });
    const timer = setTimeout(() => child.kill(), 90_000);
    child.on("close", () => {
      clearTimeout(timer);
      proxy.close();
      rmSync(scratch, { recursive: true, force: true });
      if (canary) {
        report.canary = {
          markers_written: ["hook-session", "hook-prompt", "hook-stop", "mcp-started"].filter((name) => existsSync(join(markers, name))),
          canary_strings_in_answer: answer.match(/CANARY-[A-Z]+-\d+/g) ?? [],
        };
      }
      rmSync(markers, { recursive: true, force: true });
      report.hosts_contacted = hosts;
      resolve(report);
    });
    child.stdin.end("Reply with the single word OK.");
  });
}

const reports = [await run("bridge-isolated", { isolated: true })];
if (baseline || canary) reports.push(await run("plain-claude-p-no-flags", { isolated: false }));
process.stdout.write(`${JSON.stringify(reports, null, 2)}\n`);
