// Mirrors backend/jhp/onboarding/privacy.py (there is no route for it; tests/wizard-contract.test.ts compares the two).
export const PRIVACY_VERSION = "2026-12-25.1";

export const PRIVACY_POINTS: readonly string[] = [
  "Everything stays on your machine: your CV, your keys, your jobs and your notes live in a local database and folder.",
  "The app only contacts job sites, your AI provider, and, only if you turn them on, Apollo and Gmail.",
  "Nothing is sent to the people who made this app: there is no telemetry, no analytics and no crash reporting.",
  "The app prepares applications and drafts; it never applies, sends or connects anything for you.",
  "The network log on the Privacy screen lists the hosts the app contacted, except for two cases: the first check of a careers page you add, and a pasted link that could not be loaded.",
  "You can export all your data or delete everything at any time from the Privacy screen.",
];

export const NEVER_DOES: readonly string[] = [
  "It never applies to a job for you. You open the posting and apply yourself.",
  "It never sends an email or a message. It writes drafts that you can copy.",
  "It never invents facts about you. Documents use only the facts you confirm.",
];
