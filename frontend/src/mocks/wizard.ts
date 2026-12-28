// The rules of backend/jhp/onboarding/wizard.py that the UI depends on, so tests fail when the UI sends something the real API refuses.
import { http, HttpResponse, type HttpHandler } from "msw";
import type * as T from "@/api/generated/types";
import { PRIVACY_VERSION } from "@/features/wizard/privacy";
import { getMockState } from "./state";

type AddTask = (kind: T.TaskKind, result?: Record<string, unknown> | null) => T.Task;
type Block = Record<string, unknown>;
const json = (body: unknown, status = 200) => HttpResponse.json(body as never, { status });
const blocked = (...reasons: string[]) => json({ detail: { reasons } }, 409);
const invalid = (loc: Array<string | number>, msg: string) => json({ detail: [{ loc, msg }] }, 422);

export const WIZARD_KEYS = ["privacy", "ai", "apollo", "cv", "hunt", "schedule", "sources", "gmail", "boards", "enable"];
export const WIZARD_REQUIRED = [0, 1, 4, 5];
const SERVER_KEYS = ["tasks", "proposal", "proposal_for"];
const FIELDS: Record<string, string[]> = {
  privacy: ["acknowledged", "version"],
  ai: ["provider", "models", "compatible_base_url", "compatible_model", "quality_opus", "caps"],
  apollo: ["skipped", "credits_per_run", "max_per_company"],
  cv: ["choice"], hunt: ["template_id", "other_description", "proposal_confirmed"], schedule: ["slot_times", "tz", "catch_up_window_h"],
  sources: ["disabled_seed_ids", "tiers", "tos_acknowledged"], gmail: ["choice"], boards: ["choice"], enable: ["enable_schedule"],
};
const hasKey = (name: string) => getMockState().secrets.some((s) => s.name === name && s.last4);

function claimProblem(number: number, data: Record<string, Block>, aiStatus: string | undefined): string | null {
  const { profile, wizard } = getMockState();
  const block = data[WIZARD_KEYS[number] ?? ""];
  if (!block) return "no data saved for this step";
  if (number === 1 && aiStatus !== "ok") return "the AI key test has not succeeded yet";
  if (number === 2 && !block.skipped && !hasKey("apollo")) return "save an Apollo key or skip this step";
  if (number !== 4) return null;
  if (!profile.target_titles?.length || !profile.target_locations?.length || profile.template_id !== block.template_id) return "save target titles and locations for this job type first";
  return block.template_id === "other" && !(wizard.data?.proposal && block.proposal_confirmed) ? "review and confirm the proposed keywords first" : null;
}

function gateReasons(aiStatus: string | undefined): string[] {
  const { facts, profile } = getMockState();
  return [
    ...(aiStatus === "ok" ? [] : ["ai_key_not_ok"]),
    ...(facts.some((f) => f.status === "confirmed") ? [] : ["no_confirmed_facts"]),
    ...(profile.target_titles?.length ? [] : ["no_target_titles"]),
    ...(profile.target_locations?.length ? [] : ["no_target_locations"]),
  ];
}

export function putWizard(incoming: T.WizardState, addTask: AddTask) {
  const state = getMockState();
  const data: Record<string, Block> = {};
  for (const [key, raw] of Object.entries(incoming.data ?? {})) {
    if (SERVER_KEYS.includes(key)) continue;
    if (!WIZARD_KEYS.includes(key)) return invalid(["data", key], "unknown wizard step");
    const extra = Object.keys(raw as Block).find((field) => !FIELDS[key]!.includes(field));
    if (extra) return invalid(["data", key, extra], "Extra inputs are not permitted");
    data[key] = raw as Block;
  }
  if (data.privacy && (data.privacy.acknowledged !== true || data.privacy.version !== PRIVACY_VERSION)) return invalid(["data", "privacy"], "acknowledge the current privacy notice");
  const tiers = (data.sources?.tiers ?? {}) as T.SourceTiers;
  const acks = (data.sources?.tos_acknowledged ?? []) as string[];
  if ((["t2", "t3", "t4"] as const).some((tier) => tiers[tier] && !acks.includes(tier))) return invalid(["data", "sources"], "needs its terms-of-service warning acknowledged");

  const ai = state.settings.ai ?? {};
  const aiChanged = data.ai !== undefined && (
    data.ai.provider !== ai.provider
    || JSON.stringify(data.ai.models) !== JSON.stringify(ai.models)
    || (data.ai.compatible_base_url ?? null) !== (ai.compatible_base_url ?? null)
    || (data.ai.compatible_model ?? null) !== (ai.compatible_model ?? null)
  );
  const aiStatus = aiChanged ? "untested" : ai.status;
  const acknowledged = data.privacy !== undefined || state.settings.privacy_ack_version === PRIVACY_VERSION;
  if (data.enable?.enable_schedule && !state.schedule.enabled) {
    const reasons = gateReasons(aiStatus);
    if (reasons.length) return blocked(...reasons);
  }
  const completed = [...new Set(incoming.completed_steps ?? [])].sort((a, b) => a - b);
  if (completed.length && !completed.includes(0)) return invalid(["completed_steps"], "step 0 (privacy) must be completed first");
  for (const number of completed) {
    const problem = claimProblem(number, data, aiStatus);
    if (problem) return invalid(["completed_steps", number], problem);
  }
  const step = incoming.step ?? 0;
  if (step > (WIZARD_REQUIRED.find((n) => !completed.includes(n)) ?? 9)) return invalid(["step"], "finish the earlier required steps first");
  if (step > 0 && !acknowledged) return invalid(["step"], "acknowledge the privacy notice first");

  const settings = { ...state.settings };
  if (acknowledged) settings.privacy_ack_version = PRIVACY_VERSION;
  if (data.ai) settings.ai = { ...ai, ...data.ai, status: aiStatus } as T.AiSettings;
  if (data.apollo) settings.apollo = { ...settings.apollo, enabled: !data.apollo.skipped && hasKey("apollo"), credits_per_run: Number(data.apollo.credits_per_run ?? 4) };
  if (data.sources) settings.sources_tiers = { ...settings.sources_tiers, ...tiers };
  if (data.enable && data.schedule) state.schedule = { ...state.schedule, ...(data.schedule as Partial<T.Schedule>), enabled: data.enable.enable_schedule === true };
  const kept = Object.fromEntries(Object.entries(state.wizard.data ?? {}).filter(([key]) => SERVER_KEYS.includes(key)));
  const saved: Record<string, unknown> = { ...data, ...kept };
  const description = data.hunt?.template_id === "other" ? data.hunt.other_description : null;
  const asked = (saved.tasks as Block | undefined)?.propose_template;
  const retry = step === 4 && !data.hunt?.proposal_confirmed && state.tasks.find((t) => t.id === asked)?.status === "failed";
  if (description && (saved.proposal_for !== description || retry)) {
    saved.proposal_for = description;
    saved.tasks = { ...(saved.tasks as Block | undefined), propose_template: addTask("propose_template", { stored: true }).id };
    saved.proposal = { name: "Proposed", role_families: ["Teaching"], target_titles: ["Physics Teacher"], include_keywords: ["physics"], exclude_keywords: ["intern"], rubric_weights: [{ key: "skills_match", value: 1 }], rationale: "Synthetic." };
  }
  state.settings = settings;
  state.wizard = { step, completed_steps: completed, data: saved };
  return json(state.wizard);
}

export const wizardHandlers = (addTask: AddTask): HttpHandler[] => [
  http.post("/api/wizard/test-ai", () => {
    const state = getMockState();
    const provider = state.settings.ai?.provider ?? "anthropic";
    const name = { anthropic: "ai:anthropic", gemini: "ai:gemini", claude_cli: "claude_bridge_token", openai_compatible: "ai:openai_compatible", ollama: null }[provider];
    if (state.settings.privacy_ack_version === null) return blocked("privacy_not_acknowledged");
    if (provider === "openai_compatible" && (!state.settings.ai?.compatible_base_url || !state.settings.ai.compatible_model)) return blocked("compatible_settings_missing");
    if (name && provider !== "openai_compatible" && !hasKey(name)) return blocked("no_key_saved");
    // A key containing "bad" is rejected, like a provider would.
    const status = name && state.receivedSecrets[name]?.includes("bad") ? "invalid_key" : "ok";
    state.settings = { ...state.settings, ai: { ...state.settings.ai, status } };
    state.secrets = state.secrets.map((s) => (s.name === name ? { ...s, status } : s));
    return json({ task_id: addTask("test_ai_key", { ok: status === "ok", status, models: [], detail: "raw provider text", gate: { passed: 3, total: 3, triage_model: "m" } }).id }, 202);
  }),
  http.post("/api/wizard/test-apollo", () => (hasKey("apollo") ? json({ task_id: addTask("test_apollo", { status: "ok", http_status: 200, detail: null }).id }, 202) : blocked("no_key_saved"))),
  http.post("/api/sources/add-url", async ({ request }) => {
    const { url } = (await request.json()) as T.AddSourceUrl;
    const slug = /^https:\/\/jobs\.lever\.co\/([a-z0-9-]+)/.exec(url)?.[1];
    const result = slug
      ? { detected: true, provider: "lever", kind: "ats_api", name: "Example Robotics", entry: { slug }, location_policy: "standard", verification: { status: "reachable", count: 2, http_status: 200, sample_titles: ["<img src=x onerror=alert(1)> Engineer"] } }
      : { detected: false, reason: "unrecognized_careers_url" };
    return json({ task_id: addTask("detect_source", result).id }, 202);
  }),
  http.post("/api/sources/custom", async ({ request }) => {
    const state = getMockState();
    const { entry = {}, location_policy = "standard", ...body } = (await request.json()) as T.SourceCustom;
    const source: T.Source = { ...body, id: 900 + state.sources.length, scope: "custom", enabled: true, config: { entry, location_policy } };
    state.sources = [...state.sources, source];
    return json(source, 201);
  }),
];
