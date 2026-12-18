export interface StepInfo {
  number: number;
  key: string;
  title: string;
  optional: boolean;
}

// Screens 0-9 of the first-run wizard (local-first design, section 3). Required steps: 0, 1, 4, 5.
export const STEPS: readonly StepInfo[] = [
  { number: 0, key: "privacy", title: "Welcome and privacy", optional: false },
  { number: 1, key: "ai", title: "AI provider", optional: false },
  { number: 2, key: "apollo", title: "Apollo contacts", optional: true },
  { number: 3, key: "cv", title: "Your CV", optional: true },
  { number: 4, key: "hunt", title: "What you are hunting", optional: false },
  { number: 5, key: "schedule", title: "Schedule", optional: false },
  { number: 6, key: "sources", title: "Sources", optional: true },
  { number: 7, key: "gmail", title: "Gmail alerts", optional: true },
  { number: 8, key: "boards", title: "Job boards", optional: true },
  { number: 9, key: "enable", title: "Dry run and enable", optional: false },
];
export const REQUIRED_STEPS = [0, 1, 4, 5] as const;
export const LAST_STEP = 9;

/** The furthest step the server accepts: the first required step that is not completed (or the last step). */
export function furthestStep(completed: readonly number[]): number {
  return REQUIRED_STEPS.find((n) => !completed.includes(n)) ?? LAST_STEP;
}

export const SERVER_REASONS: Record<string, string> = {
  privacy_not_acknowledged: "Acknowledge the privacy notice first.",
  ai_key_not_ok: "Test your AI key successfully first.",
  no_confirmed_facts: "Confirm at least one fact from your CV first.",
  no_target_titles: "Add at least one target job title first.",
  no_target_locations: "Add at least one target location first.",
  no_key_saved: "Save a key first.",
};
