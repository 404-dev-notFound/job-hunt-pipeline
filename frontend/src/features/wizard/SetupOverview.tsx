import { ChevronRight } from "lucide-react";
import { Link } from "react-router";
import { useBaseCv, useSchedule, useSettings, useSources } from "@/api/hooks";
import { Card } from "@/components/ui/misc";
import { PROVIDER_NAME, STATUS_TEXT } from "@/lib/ai-providers";
import { formatUsd } from "@/lib/jobs";
import { useIntegration, useProfile } from "./api";
import { completedSteps, furthestStep, isFinished, STEPS } from "./steps";

/** What each screen holds, by step key: the words people look for when they want to change something. */
const HOLDS: Record<string, string> = {
  privacy: "What the app does with your data",
  ai: "Provider, API key and spend limits",
  apollo: "Contact lookup with your own key",
  cv: "Your CV file and the facts read from it",
  hunt: "Job type, job titles, locations, ways of working, languages and keywords",
  schedule: "Run times and time zone",
  sources: "Which companies the app checks",
  gmail: "Job alert emails",
  boards: "Saving postings from your browser",
  enable: "Summary, automatic runs on or off, and a new run",
};
const LISTED = 3;
const short = (items: readonly string[] | undefined): string =>
  !items?.length ? "" : items.slice(0, LISTED).join(", ") + (items.length > LISTED ? ` and ${items.length - LISTED} more` : "");

/** The saved value of each step in a few words. Never a key: only what the API returns about it. */
function useCurrentValues(): Record<string, string> {
  const settings = useSettings().data;
  const profile = useProfile().data;
  const schedule = useSchedule().data;
  const sources = useSources().data?.filter((s) => !s.retired);
  const cv = useBaseCv().data;
  const gmail = useIntegration("gmail").data;
  const ai = settings?.ai;
  return {
    ai: ai ? `${PROVIDER_NAME[ai.provider ?? "anthropic"]}, ${(STATUS_TEXT[ai.status ?? "untested"] ?? "").toLowerCase()}${ai.caps?.usd_per_day === undefined ? "" : `, up to ${formatUsd(ai.caps.usd_per_day)} per day`}` : "",
    apollo: settings ? (settings.apollo?.enabled ? "On" : "Off") : "",
    cv: cv?.file_name ?? "",
    hunt: [short(profile?.target_titles), short(profile?.target_locations)].filter(Boolean).join(" in "),
    schedule: schedule ? `${schedule.slot_times.join(", ")} (${schedule.tz ?? "UTC"})` : "",
    sources: sources ? `${sources.filter((s) => s.enabled).length} of ${sources.length} selected` : "",
    gmail: gmail ? (gmail.status === "ok" ? "Connected" : "Not connected") : "",
    boards: settings ? (settings.sources_tiers?.t2 ? "On" : "Off") : "",
    enable: schedule ? `Automatic runs ${schedule.enabled ? "on" : "off"}` : "",
  };
}

/** Links to every setup screen with the value saved now. Shown at /setup once setup is finished, and in Settings. */
export function SetupOverview() {
  const settings = useSettings();
  const values = useCurrentValues();
  if (!settings.data) return null; // the page around it shows loading and errors
  const wizard = settings.data.wizard ?? {};
  const finished = isFinished(wizard);
  const limit = finished ? STEPS.length : furthestStep(completedSteps(wizard, settings.data));
  return (
    <Card aria-labelledby="setup-overview-heading">
      <h2 id="setup-overview-heading" className="text-base font-medium">{finished ? "Change your setup" : "Finish your setup"}</h2>
      <p className="mt-1 text-text-secondary">{finished ? "Open any part, change it and save. Everything else stays as it is." : "Later parts open when the earlier ones are done."}</p>
      <ul className="mt-3 flex flex-col divide-y divide-border">
        {STEPS.map((step) => {
          const text = (
            <span className="min-w-0 flex-1">
              <span className="block font-medium">{step.title}</span>
              <span className="block text-text-secondary">{HOLDS[step.key]}</span>
              {values[step.key] ? <span className="block text-meta break-words text-text-muted">Now: {values[step.key]}</span> : null}
            </span>
          );
          return (
            <li key={step.key}>
              {step.number <= limit ? (
                <Link to={`/setup/${step.number}`} className="flex items-center gap-3 rounded-control px-2 py-2.5 hover:bg-surface-2">{text}<ChevronRight className="size-4 shrink-0 text-text-secondary" aria-hidden /></Link>
              ) : <div className="flex items-center gap-3 px-2 py-2.5">{text}</div>}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
