// Mirrors backend/jhp/onboarding/privacy.py (there is no route for it; tests/wizard-contract.test.ts compares the two).
export const PRIVACY_VERSION = "2026-12-28.1";

export const PRIVACY_POINTS: readonly string[] = [
  "Your CV, keys, jobs and notes are stored on your machine.",
  "Your CV and job postings go to the AI service you select. The app also contacts job sites and the integrations you enable.",
  "Nothing is sent to the people who made this app: there is no telemetry, no analytics and no crash reporting.",
  "You submit your own applications and LinkedIn messages. Gmail sends follow-ups only when you enable sending and schedule one for a job.",
  "The network log on the Privacy screen lists the hosts the app contacted, except for two cases: the first check of a careers page you add, and a pasted link that could not be loaded.",
  "You can export all your data or delete everything at any time from the Privacy screen.",
];

export const NEVER_DOES: readonly string[] = [
  "It never applies to a job for you. You open the posting and apply yourself.",
  "You send LinkedIn messages yourself. You can copy a follow-up draft from the job page.",
  "It never invents facts about you. Documents use only the facts you confirm.",
];
