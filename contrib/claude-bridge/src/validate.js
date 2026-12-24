// Strict validation of POST /v1/complete. Unknown keys, wrong types and oversize values are refused with 400.
import { LIMITS, TIERS } from "./limits.js";

const KEYS = new Set(["system", "user", "json_schema", "max_output_tokens", "model_tier", "deadline_s"]);

/** @returns {{ ok: true, value: object } | { ok: false, message: string }} */
export function validateCompleteRequest(body) {
  if (body === null || typeof body !== "object" || Array.isArray(body)) return { ok: false, message: "body must be a JSON object" };
  for (const key of Object.keys(body)) if (!KEYS.has(key)) return { ok: false, message: `unknown field: ${key.slice(0, 40)}` };
  const { system, user, json_schema: schema, max_output_tokens: maxTokens, model_tier: tier, deadline_s: deadline } = body;
  if (typeof user !== "string" || user.trim() === "") return { ok: false, message: "user must be a non-empty string" };
  if (user.length > LIMITS.maxUserChars) return { ok: false, message: "user is too long" };
  if (system !== undefined && (typeof system !== "string" || system.length > LIMITS.maxSystemChars)) return { ok: false, message: "system must be a string within the size limit" };
  if (!TIERS.includes(tier)) return { ok: false, message: "model_tier must be triage, score or tailor" };
  if (maxTokens !== undefined && (!Number.isInteger(maxTokens) || maxTokens < 1 || maxTokens > LIMITS.maxOutputTokens)) {
    return { ok: false, message: `max_output_tokens must be a whole number from 1 to ${LIMITS.maxOutputTokens}` };
  }
  if (deadline !== undefined && (!Number.isInteger(deadline) || deadline < LIMITS.minDeadlineS || deadline > LIMITS.maxTimeoutS)) {
    return { ok: false, message: `deadline_s must be a whole number from ${LIMITS.minDeadlineS} to ${LIMITS.maxTimeoutS}` };
  }
  if (schema !== undefined) {
    if (schema === null || typeof schema !== "object" || Array.isArray(schema)) return { ok: false, message: "json_schema must be an object" };
    if (Buffer.byteLength(JSON.stringify(schema), "utf8") > LIMITS.maxSchemaBytes) return { ok: false, message: "json_schema is too large" };
  }
  return {
    ok: true,
    value: { system, user, json_schema: schema, max_output_tokens: maxTokens ?? LIMITS.defaultOutputTokens, model_tier: tier, deadline_s: deadline },
  };
}
