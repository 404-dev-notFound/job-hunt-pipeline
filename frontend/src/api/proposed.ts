// Contract requests: the UI needs these reads but backend/contracts/openapi.json does not define them yet.
// Until the contract adds them, the UI calls the proposed paths and degrades gracefully on 404/501.
//   GET /api/jobs/{id}/evaluation  -> Evaluation (the stored evaluate-step output: gates, dimensions, evidence)
//   GET /api/jobs/{id}/contacts    -> Contact[]   (the contract only has POST and DELETE for contacts)
import type { Contact } from "./generated/types";
import { markUnauthorized } from "./access";
import { APP_HEADER, ApiError } from "./client";

export type GateVerdict = "PASS" | "FAIL" | "FLAG";
export interface Gate {
  verdict: GateVerdict;
  note: string;
  quote?: string | null;
  required?: string[];
}
export interface EvaluationDimension {
  id: "skills_match" | "experience_level" | "culture_behavioral" | "career_direction" | "compensation";
  score_0_100: number;
  evidence_level: "supported" | "partial" | "unknown";
  rationale: string;
  evidence: Array<{ quote: string; source: "jd" | "profile" }>;
}
export interface EvaluationRequirement {
  requirement: string;
  jd_quote: string;
  importance: "critical" | "high" | "meaningful" | "preferred" | "low_signal";
  evidence_tier: "stated" | "structural" | "inferred";
  match: "yes" | "partial" | "no" | "unknown";
  fact_ids: number[];
}
export interface StrengthGap {
  text: string;
  kind: "existing" | "supported_by_resume" | "gap";
  skill_tag?: string | null;
  fact_ids?: number[];
}
export interface Evaluation {
  rubric_version: string;
  gates: { eligibility: Gate; language: Gate; location: Gate; work_auth: Gate; experience?: Gate | null; education?: Gate | null };
  dimensions: EvaluationDimension[];
  requirements: EvaluationRequirement[];
  risk_flags: Array<{ code: string; severity: "hard" | "soft"; quote?: string | null }>;
  legitimacy: { tier: "high_confidence" | "proceed_with_caution" | "suspicious"; signals: Array<{ code: string; note: string }> };
  strengths: StrengthGap[];
  gaps: StrengthGap[];
  archetype: string;
  positioning_band: "challenge" | "target" | "safety_net" | "out_of_scope";
  verification?: { total_months?: number | null; score_cap?: number | null; notes: Array<{ code: string; note: string }> } | null;
  next_action: "apply" | "tailor_and_apply" | "research_first" | "review" | "skip";
}

async function getJson<R>(path: string): Promise<R | null> {
  const response = await fetch(path, { headers: { ...APP_HEADER, Accept: "application/json" }, credentials: "same-origin" });
  if (response.status === 401) markUnauthorized();
  if (response.status === 404 || response.status === 501) return null;
  if (!response.ok) throw new ApiError(response.status, `Request failed with status ${response.status}`);
  return (await response.json()) as R;
}

export const getEvaluation = (jobId: string) => getJson<Evaluation>(`/api/jobs/${encodeURIComponent(jobId)}/evaluation`);
export const getContacts = async (jobId: string) =>
  (await getJson<Contact[]>(`/api/jobs/${encodeURIComponent(jobId)}/contacts`)) ?? [];
