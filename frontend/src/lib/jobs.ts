import type { Job } from "@/api/generated/types";
import type { BadgeTone } from "@/components/ui/misc";

export type JobStatus = Job["status"];

export const SYSTEM_STATUSES: JobStatus[] = ["Needs scoring", "Queued", "Below threshold"];
/** Statuses the user may set (JobPatch contract). Everything else is system-managed. */
export const USER_STATUSES: JobStatus[] = ["Applied", "Interview", "Offer", "Rejected", "Skipped"];
export const BOARD_STATUSES: JobStatus[] = ["Ready to review", "Applied", "Interview", "Offer", "Rejected", "Skipped"];
export const ALL_STATUSES: JobStatus[] = [...SYSTEM_STATUSES, ...BOARD_STATUSES];

export const isUserStatus = (status: JobStatus): boolean => USER_STATUSES.includes(status);

export const STATUS_TONE: Record<JobStatus, BadgeTone> = {
  "Needs scoring": "neutral",
  Queued: "neutral",
  "Below threshold": "neutral",
  "Ready to review": "accent",
  Applied: "accent",
  Interview: "success",
  Offer: "success",
  Rejected: "danger",
  Skipped: "neutral",
};

/** The pipeline could not read the job text (backend/jhp/domain/description.py): fit_summary starts with this and says why. */
const NEEDS_DESCRIPTION = "Needs description";
export const needsDescription = (job: Pick<Job, "status" | "fit_summary">): boolean =>
  job.status === "Needs scoring" && (job.fit_summary ?? "").startsWith(NEEDS_DESCRIPTION);

export function jobTitle(job: Pick<Job, "role" | "company" | "job_id">): string {
  return [job.role, job.company].filter(Boolean).join(", ") || job.job_id;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? ""
    : `${date.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })} ${date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" })} UTC`;
}

export const formatUsd = (value: number): string => `$${value.toFixed(2)}`;
