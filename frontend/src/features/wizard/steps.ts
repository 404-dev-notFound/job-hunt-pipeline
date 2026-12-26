import type { Settings, WizardState } from "@/api/generated/types";
import { PRIVACY_VERSION } from "./privacy";

export interface StepInfo {
  number: number;
  key: string;
  title: string;
  optional: boolean;
}

/** The screens in the backend's order (STEP_KEYS and REQUIRED_STEPS in backend/jhp/onboarding/steps.py; tests compare them). */
export const STEPS: readonly StepInfo[] = [
  { number: 0, key: "privacy", title: "Welcome", optional: false },
  { number: 1, key: "ai", title: "AI provider", optional: false },
  { number: 2, key: "apollo", title: "Apollo contacts", optional: true },
  { number: 3, key: "cv", title: "Your CV", optional: true },
  { number: 4, key: "hunt", title: "Jobs you want", optional: false },
  { number: 5, key: "schedule", title: "Schedule", optional: false },
  { number: 6, key: "sources", title: "Job sources", optional: true },
  { number: 7, key: "gmail", title: "Gmail alerts", optional: true },
  { number: 8, key: "boards", title: "Browser extension", optional: true },
  { number: 9, key: "enable", title: "Check and run", optional: true },
];
export const LAST_STEP = STEPS.length - 1;
export const STEP_KEYS: readonly string[] = STEPS.map((s) => s.key);
const AI_STEP = 1;
const REQUIRED = STEPS.filter((s) => !s.optional).map((s) => s.number);

export type Block = Record<string, unknown>;
export const asBlock = (value: unknown): Block => (value && typeof value === "object" && !Array.isArray(value) ? (value as Block) : {});

/** Saved answers by step key. Server-owned keys (tasks, proposal) and unknown keys are left out: the API refuses unknown ones. */
export const savedBlocks = (state: WizardState): Record<string, Block> =>
  Object.fromEntries(Object.entries(state.data ?? {}).filter(([key]) => STEP_KEYS.includes(key)).map(([key, value]) => [key, asBlock(value)]));

/** Setup was finished once: from then on /setup is the place to change single answers, in any order. */
export const isFinished = (state: Pick<WizardState, "completed_steps">): boolean => state.completed_steps?.includes(LAST_STEP) ?? false;

/** Steps that still count as done: the API re-checks every claim on each save, so a stale one would block all saving. */
export function completedSteps(state: WizardState, settings: Settings): number[] {
  const blocks = savedBlocks(state);
  // A key test started from the AI screen re-opens that step. After setup is finished a passed test is enough to close it again.
  const claimed = isFinished(state) ? [...new Set([...(state.completed_steps ?? []), AI_STEP])].sort((a, b) => a - b) : (state.completed_steps ?? []);
  return claimed.filter((number) => {
    const key = STEP_KEYS[number];
    if (!key || !blocks[key]) return false;
    if (key === "privacy") return settings.privacy_ack_version === PRIVACY_VERSION;
    if (key === "ai") return settings.ai?.status === "ok";
    return true;
  });
}

/** The furthest screen the API accepts: the first unfinished required step, or the last screen. */
export const furthestStep = (completed: readonly number[]): number => REQUIRED.find((n) => !completed.includes(n)) ?? LAST_STEP;

/** True until the user has saved anything in the wizard: the first visit goes straight to setup. */
export const isFirstVisit = (settings: Settings | undefined): boolean =>
  settings !== undefined && !settings.wizard?.completed_steps?.length && !settings.wizard?.step;
