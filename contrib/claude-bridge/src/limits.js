// Fixed limits of the bridge. Nothing here is read from the request.
export const LIMITS = Object.freeze({
  maxRequestBytes: 256 * 1024, // whole HTTP body
  maxSystemChars: 100_000,
  maxUserChars: 200_000,
  maxSchemaBytes: 16 * 1024, // goes into argv: keep far below the Windows command-line limit
  maxOutputTokens: 32_000,
  defaultOutputTokens: 4_096,
  maxStdoutBytes: 1024 * 1024, // what the CLI may print before it is killed
  maxStderrBytes: 16 * 1024,
  maxQueued: 4, // waiting requests behind the one that is running
  minDeadlineS: 5, // smallest deadline_s a caller may ask for
  defaultTimeoutS: 180,
  maxTimeoutS: 600,
  maxTurnsWithSchema: 2, // the model answers through one built-in StructuredOutput call: that is turn 1, the reply is turn 2
  maxTurnsText: 1,
});

export const TIERS = Object.freeze(["triage", "score", "tailor"]);
export const DEFAULT_MODELS = Object.freeze({ triage: "haiku", score: "sonnet", tailor: "sonnet" });
// The CLI counts thinking tokens inside the output cap, so the cap given to the CLI is the request's cap plus this
// headroom per effort level (a 400-token cap with a thinking model failed in a real run).
export const THINKING_HEADROOM = Object.freeze({ low: 1024, medium: 4096 });
export const DEFAULT_EFFORT = Object.freeze({ triage: "low", score: "medium", tailor: "medium" });

/** The only CLI version the isolation flags were verified on. Older versions are refused. */
export const VERIFIED_CLI_VERSION = "2.1.357";
export const DEFAULT_PORT = 47821;
