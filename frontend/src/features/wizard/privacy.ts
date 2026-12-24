// Mirrors backend/jhp/onboarding/privacy.py (a backend test checks the version matches).
export const PRIVACY_VERSION = "2026-12-09.1";

export const PRIVACY_POINTS: readonly string[] = [
  "Everything stays on your machine: your CV, your keys, your jobs and your notes live in a local database and folder.",
  "The app only contacts job sites, your AI provider, and, only if you turn them on, Apollo and Gmail.",
  "Nothing is sent to the people who made this app: there is no telemetry, no analytics and no crash reporting.",
  "The app prepares applications and drafts; it never applies, sends or connects anything for you.",
  "Every outbound request is listed by host in the network log on the Privacy screen.",
  "You can export all your data or delete everything at any time from the Privacy screen.",
];
