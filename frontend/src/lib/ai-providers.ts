import type { AiSettings, SecretInfo } from "@/api/generated/types";

export type Provider = NonNullable<AiSettings["provider"]>;

export const SECRET_FOR: Record<Provider, SecretInfo["name"] | null> = { anthropic: "ai:anthropic", gemini: "ai:gemini", ollama: null, claude_cli: "claude_bridge_token", openai_compatible: "ai:openai_compatible" };
export const KEY_LABEL: Record<Provider, string> = { anthropic: "Anthropic API key", gemini: "Gemini API key", ollama: "", claude_cli: "Bridge token", openai_compatible: "API key" };
export const PROVIDER_NAME: Record<Provider, string> = { anthropic: "Anthropic", gemini: "Gemini", ollama: "Ollama (local)", claude_cli: "Claude subscription (experimental bridge)", openai_compatible: "OpenAI-compatible" };
export const STATUS_TEXT: Record<string, string> = {
  untested: "Not tested yet", ok: "Working", invalid_key: "The provider rejected the key", no_credit: "The account has no credit",
  rate_limited: "Rate limited, try later", org_not_allowed: "Your organisation does not allow this key", network: "Could not reach the provider",
};
export const BRIDGE_WARNING =
  "Experimental and off by default. Runs the Claude command-line tool that is logged in on this computer, through a small bridge you " +
  "start yourself. Your plan's usage limits apply and calls are slower. Whether Anthropic allows this use is not settled; you accept that " +
  "risk. Read docs/CLAUDE_BRIDGE.md first.";
