import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { call } from "@/api/client";
import type { Run } from "@/api/generated/types";
import { useFacts, useRunNow, useSources } from "@/api/hooks";
import { buttonVariants } from "@/components/ui/button";
import { Label } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { PROVIDER_NAME } from "@/lib/ai-providers";
import { friendlyError, reasonText } from "@/lib/friendly-error";
import { useProfile } from "../api";
import { CapsFields, parseCaps, useCapsDraft } from "../CapsFields";
import { useWizard } from "../controller";
import { useScheduleAnswers } from "../schedule-answers";
import { StepFrame } from "../StepFrame";

const STEP = 9;
const RUN_POLL_MS = 3000;
const RUN_TEXT: Record<Run["status"], string> = {
  queued: "The run is waiting to start.", running: "The run is in progress. You can leave this page.", succeeded: "The run is finished.",
  partial: "The run finished, but some parts did not work.", failed: "The run did not work. Try again from the Today page.",
  budget_stopped: "The run stopped at your spend limit.", skipped_missed: "The run was skipped.", cancelled: "The run was cancelled.",
};
const isActive = (status: Run["status"] | undefined): boolean => status === undefined || status === "queued" || status === "running";

/** What a finished run chose, in words: a run can work and still find nothing good enough to prepare. */
function outcomeText(run: Run | undefined): string {
  const chosen = run?.counts?.qualified;
  if (!run || isActive(run.status) || chosen === undefined) return "Prepared jobs appear on the Today page for you to review. Nothing is sent.";
  if (chosen === 0) return "No job was a clear enough match to prepare by itself this time. The Jobs page shows everything that was found, with the reasons.";
  return `${chosen === 1 ? "1 job was" : `${chosen} jobs were`} chosen to prepare. Review them on the Today page. Nothing is sent.`;
}

function RunProgress({ id }: { id: number }) {
  const run = useQuery({
    queryKey: ["runs", id],
    queryFn: ({ signal }) => call("get_api_runs_id", { path: { id }, signal }),
    refetchInterval: (query) => (isActive(query.state.data?.status) ? RUN_POLL_MS : false),
  });
  return (
    <Card aria-label="Your first run" className="flex flex-col gap-3">
      <p role="status" className="font-medium">{run.data ? RUN_TEXT[run.data.status] : run.isError ? friendlyError(run.error) : "The run is waiting to start."}</p>
      <p className="text-text-secondary">{outcomeText(run.data)}</p>
      <div><Link className={buttonVariants()} to="/">Go to Today</Link></div>
    </Card>
  );
}

export function FinishStep() {
  const { settings, save, saving, setError } = useWizard();
  const ai = settings.ai ?? {};
  const facts = useFacts();
  const profile = useProfile();
  const sources = useSources();
  const runNow = useRunNow();
  const { draft: caps, setDraft: setCaps, edited: editedCaps, markSaved } = useCapsDraft(ai.caps ?? {});
  const schedule = useScheduleAnswers();
  // null until the user touches the switch: then it follows the live schedule, which Settings may have changed.
  const [choice, setChoice] = useState<boolean | null>(null);
  const auto = choice ?? schedule.enabled;
  const [runId, setRunId] = useState<number | null>(null);
  const [finished, setFinished] = useState(false);

  const confirmed = (facts.data ?? []).filter((f) => f.status === "confirmed").length;
  const unchecked = (facts.data ?? []).filter((f) => f.status === "unverified").length;
  const loaded = Boolean(facts.data && profile.data);
  const titles = profile.data?.target_titles ?? [];
  const locations = profile.data?.target_locations ?? [];
  // The same rules as schedule_blockers in backend/jhp/onboarding/gate.py; the API checks them again.
  const blockers: Array<{ code: string; step: number }> = !loaded ? [] : [
    ...(ai.status === "ok" ? [] : [{ code: "ai_key_not_ok", step: 1 }]),
    ...(confirmed ? [] : [{ code: "no_confirmed_facts", step: 3 }]),
    ...(titles.length ? [] : [{ code: "no_target_titles", step: 4 }]),
    ...(locations.length ? [] : [{ code: "no_target_locations", step: 4 }]),
  ];
  const ready = loaded && blockers.length === 0;
  const parsedCaps = parseCaps(caps, ai.caps ?? {});
  const times = schedule.slot_times;
  const zone = schedule.tz;

  const complete = async (): Promise<boolean> => {
    // Everything is read again at the moment of saving, so a limit or the schedule changed in Settings or in another tab is kept.
    // "enable" is applied together with the saved schedule times, which the save takes from the live schedule once it was applied.
    const sent = caps;
    const edited = editedCaps();
    const state = await save({
      blocks: {
        ai: ({ settings: live }) => ({ provider: live.ai?.provider, models: live.ai?.models, quality_opus: live.ai?.quality_opus, caps: { ...live.ai?.caps, ...edited } }),
        enable: ({ schedule: now }) => ({ enable_schedule: (choice ?? (schedule.applied ? now.enabled : false)) === true && ready }),
      },
      complete: [STEP],
      step: STEP,
    });
    if (state !== null) markSaved(sent);
    return state !== null;
  };
  const finishOnly = async () => {
    if (!parsedCaps) return setError("Check the spend limits first.");
    setFinished(await complete());
  };
  const finishAndRun = async () => {
    if (!(await complete())) return;
    try {
      setRunId((await runNow.mutateAsync(false)).id);
    } catch (e) {
      setError(friendlyError(e));
    }
  };

  const rows: Array<[string, string]> = [
    ["AI provider", PROVIDER_NAME[ai.provider ?? "anthropic"]],
    ["Confirmed facts", unchecked ? `${confirmed}, and ${unchecked} still to check` : String(confirmed)],
    ["Job titles", titles.join(", ") || "None"],
    ["Locations", locations.join(", ") || "None"],
    ["Languages", (profile.data?.languages ?? []).join(", ") || "None: no job will be prepared by itself"],
    ["Run times", Array.isArray(times) ? `${times.join(", ")} (${String(zone)})` : "None"],
    ["Job sources on", String((sources.data ?? []).filter((s) => s.enabled && !s.retired).length)],
  ];

  return (
    <StepFrame
      number={STEP}
      intro="Check your choices, set your spend limits and start the first run."
      skip={{ label: "Finish without a run", editLabel: "Save without a run", onClick: () => void finishOnly() }}
      primary={{ label: "Finish and run now", editLabel: "Save and run now", disabled: !ready || !parsedCaps || runNow.isPending || runId !== null, onClick: () => void finishAndRun() }}
      hint={runId === null && ready ? "The run uses your AI account, up to the limits above." : null}
    >
      <Card aria-labelledby="summary-heading">
        <h3 id="summary-heading" className="text-base font-medium">Your setup</h3>
        <dl className="mt-3 grid gap-x-4 gap-y-2 sm:grid-cols-[10rem_1fr]">
          {rows.map(([name, value]) => (
            <div key={name} className="contents"><dt className="text-text-secondary">{name}</dt><dd className="font-medium break-words">{value}</dd></div>
          ))}
        </dl>
      </Card>
      {facts.isError || profile.isError ? <p role="alert" className="text-danger">{friendlyError(facts.error ?? profile.error)}</p> : null}
      {blockers.length ? (
        <Card aria-labelledby="missing-heading" className="border-warning">
          <h3 id="missing-heading" className="text-base font-medium">Still missing before the first run</h3>
          <ul className="mt-2 flex flex-col gap-1">{blockers.map((b) => <li key={b.code}><Link className="underline" to={`/setup/${b.step}`}>{reasonText(b.code)}</Link></li>)}</ul>
        </Card>
      ) : null}
      <CapsFields draft={caps} onChange={setCaps} />
      <div className="flex items-start gap-3">
        <Switch id="auto-run" checked={auto && ready} disabled={!ready} onCheckedChange={setChoice} aria-describedby="auto-run-note" />
        <div>
          <Label htmlFor="auto-run">Run by itself at these times</Label>
          <p id="auto-run-note" className="text-text-secondary">The app still only prepares documents. You can switch this off in Settings.</p>
        </div>
      </div>
      {runId !== null ? <RunProgress id={runId} /> : null}
      {finished && runId === null && !saving ? <p role="status">Setup is saved. <Link className="underline" to="/">Go to Today</Link></p> : null}
    </StepFrame>
  );
}
