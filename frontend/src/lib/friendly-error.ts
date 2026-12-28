import { ApiError, TaskTimeoutError } from "@/api/client";

/** Codes the wizard API returns with a 409 (backend/jhp/onboarding/gate.py and wizard.py). */
const REASONS: Record<string, string> = {
  privacy_not_acknowledged: "Read and accept the privacy points first.",
  ai_key_not_ok: "Test your AI connection successfully first.",
  no_confirmed_facts: "Confirm at least one fact from your CV first.",
  no_target_titles: "Add at least one job title first.",
  no_target_locations: "Add at least one location first.",
  no_key_saved: "Save a key first.",
  compatible_settings_missing: "Enter an API base URL and model name.",
};

/** Messages the server is known to send, rewritten for the user. Anything else is never shown. */
const KNOWN_DETAILS: ReadonlyArray<readonly [RegExp, string]> = [
  [/^the file is empty$/, "That file is empty."],
  [/^this is not a (PDF|Word)/, "The file does not match its name. Save it again as PDF or Word and retry."],
  [/^this LaTeX file cannot be used/, "This LaTeX file uses commands the app does not allow. Remove them, or upload a PDF or Word file."],
  [/^no editable bullets were found/, "No bullet points were found in this LaTeX file. Use \\item bullets, or upload a PDF or Word file."],
  [/^a run is already queued or running$/, "A run is already in progress. Wait for it to finish."],
  [/^this fact cannot be confirmed/, "This fact cannot be confirmed as it is. Edit it first."],
  [/^this text cannot be used as a fact$/, "That text cannot be used as a fact. Reword it."],
  [/^value must be a single line/, "Paste the key as one line, without line breaks."],
  [/^Enable Gmail follow-up sending/, "Enable follow-up sending in Gmail setup and reconnect your account."],
  [/^Gmail needs a contact email/, "Add a contact email and the original sent messageâ€™s Message-ID."],
  [/^Choose a future time/, "Choose a future follow-up time."],
  [/^Resolve the current follow-up/, "Resolve the current follow-up before scheduling another."],
  [/^at most \d+ custom sources$/, "You have reached the limit for your own sources. Remove one first."],
];

const FIELD_LABELS: Record<string, string> = {
  target_titles: "job titles", target_locations: "locations", include_keywords: "keywords to look for", exclude_keywords: "keywords to avoid",
  languages: "languages", visa: "work permit note", template_id: "job type", other_description: "job description", slot_times: "run times",
  tz: "time zone", catch_up_window_h: "catch-up window", caps: "spend limits", credits_per_run: "credits per run",
  max_per_company: "contacts per company", sender_allowlist: "alert senders", url: "web address", value: "key",
  compatible_base_url: "API base URL", compatible_model: "model name", gmail_message_id: "Gmail Message-ID",
};

const STATUS_MESSAGES: Record<number, string> = {
  401: "Your session has ended. Open the login link again.",
  403: "The app refused this request. Reload the page and try again.",
  404: "That was not found. Reload the page and try again.",
  409: "This cannot be done yet. Check the earlier steps and try again.",
  413: "The file is larger than 5 MB.",
  415: "Use a PDF, Word (.docx) or LaTeX (.tex) file.",
  422: "Some values are not valid. Check them and try again.",
  429: "Too many requests. Wait a minute and try again.",
  503: "The app is still starting. Wait a moment and try again.",
};
const SERVER_ERROR = "The app had a problem. Try again. If it keeps happening, look at the container logs.";
const UNREACHABLE = "The app could not be reached. Check that it is running.";
const UNKNOWN = "That did not work. Try again.";

interface FieldError {
  loc?: unknown;
}
const detailOf = (error: ApiError): unknown => (error.detail as { detail?: unknown } | null | undefined)?.detail;

/** The `loc` paths of a 422 answer (field names only; the server never echoes values). */
export function errorLocations(error: unknown): unknown[][] {
  if (!(error instanceof ApiError) || error.status !== 422) return [];
  const detail = detailOf(error);
  return Array.isArray(detail) ? detail.map((d: FieldError) => (Array.isArray(d?.loc) ? d.loc : [])) : [];
}

function invalidFields(error: ApiError): string | null {
  const labels = errorLocations(error).flatMap((loc) => loc.filter((part): part is string => typeof part === "string" && Object.hasOwn(FIELD_LABELS, part)).map((part) => FIELD_LABELS[part]!));
  return labels.length ? `Check these values: ${[...new Set(labels)].join(", ")}.` : null;
}

function reasons(detail: unknown): string | null {
  const codes = (detail as { reasons?: unknown } | null | undefined)?.reasons;
  if (!Array.isArray(codes)) return null;
  const known = codes.filter((code): code is string => typeof code === "string" && Object.hasOwn(REASONS, code)).map((code) => REASONS[code]!);
  return known.length ? known.join(" ") : null;
}

/** One readable sentence for any failure. Raw server text and exception messages are never passed through. */
export function friendlyError(error: unknown): string {
  if (error instanceof TaskTimeoutError) return "This is taking longer than expected. It may still finish: check again in a minute.";
  if (error instanceof TypeError) return UNREACHABLE; // what fetch throws when there is no answer
  if (!(error instanceof ApiError)) return UNKNOWN;
  const detail = detailOf(error);
  const known = typeof detail === "string" ? KNOWN_DETAILS.find(([pattern]) => pattern.test(detail))?.[1] : null;
  const specific = known ?? reasons(detail) ?? (error.status === 422 ? invalidFields(error) : null);
  return specific ?? STATUS_MESSAGES[error.status] ?? (error.status >= 500 ? SERVER_ERROR : UNKNOWN);
}

export const reasonText = (code: string): string => REASONS[code] ?? UNKNOWN;
