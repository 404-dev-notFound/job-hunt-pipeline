import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Link, useParams } from "react-router";
import { keys, useRun } from "@/api/hooks";
import type { RunDetail } from "@/api/generated/types";
import { ErrorNotice, PageHeader } from "@/components/app/primitives";
import { Card, Skeleton } from "@/components/ui/misc";
import NotFound from "@/features/NotFound";
import { useAnnouncer } from "@/lib/announcer";
import { formatDateTime, formatUsd } from "@/lib/jobs";
import { ApiError } from "@/api/client";
import { formatDuration, liveStep, RUN_STATUS, TRIGGER } from "./labels";
import { StateBadge } from "./RunStatusBadge";
import { SourcesTable } from "./SourcesTable";
import { StageTimeline } from "./StageTimeline";

/** When the run on screen ends, says so and lets the job lists reload. */
function useAnnounceEnd(run: RunDetail | undefined) {
  const wasActive = useRef(false);
  const client = useQueryClient();
  const { announce } = useAnnouncer();
  useEffect(() => {
    if (!run) return;
    if (wasActive.current && !run.active) {
      announce(`Run ${run.id} has ended. ${run.summary}`);
      for (const queryKey of [keys.jobs, keys.runs, keys.schedule, keys.usage, keys.sources]) void client.invalidateQueries({ queryKey });
    }
    wasActive.current = run.active;
  }, [run, announce, client]);
}

function Reasons({ run }: { run: RunDetail }) {
  if (!run.reject_reasons?.length) return null;
  return (
    <Card aria-labelledby="reasons-heading">
      <h2 id="reasons-heading" className="text-base font-medium">Why {run.filtered_out} postings were filtered out</h2>
      <dl className="mt-3 grid grid-cols-[1fr_auto] gap-x-4 gap-y-2">
        {run.reject_reasons.map((reason) => (
          <div key={reason.code} className="contents"><dt className="text-text-secondary">{reason.label}</dt><dd className="tabular font-medium">{reason.count}</dd></div>
        ))}
      </dl>
      <p className="mt-3 text-meta text-text-muted">One posting can have several reasons. To let more through, change your titles, places or work modes.</p>
    </Card>
  );
}

function AiUse({ run }: { run: RunDetail }) {
  const ai = run.ai;
  return (
    <Card aria-labelledby="ai-heading">
      <h2 id="ai-heading" className="text-base font-medium">AI use (estimate)</h2>
      {ai?.calls ? (
        <>
          <p className="tabular mt-3">{ai.calls} calls, {((ai.tokens_in ?? 0) + (ai.tokens_out ?? 0)).toLocaleString("en-GB")} tokens, {formatUsd(ai.est_cost_usd ?? 0)}</p>
          <ul className="mt-2 text-meta text-text-muted">
            {(ai.models ?? []).map((m) => <li key={`${m.provider}-${m.model}-${m.tier}`} className="tabular">{m.model}{m.tier ? ` (${m.tier})` : ""}: {m.calls} calls</li>)}
          </ul>
        </>
      ) : <p className="mt-3 text-text-secondary">No AI calls in this run.</p>}
    </Card>
  );
}

function RunView({ run }: { run: RunDetail }) {
  const facts = [TRIGGER[run.trigger], formatDateTime(run.started_at), run.dry_run ? "dry run" : ""].filter(Boolean).join(", ");
  return (
    <>
      <PageHeader title={`Run ${run.id}`} description={facts} actions={<StateBadge {...RUN_STATUS[run.status]} busy={run.status === "running"} />} />
      <Card aria-label="Summary" className={run.active ? "mb-6 border-accent" : "mb-6"}>
        {run.active ? <p className="mb-1 flex flex-wrap justify-between gap-2 text-base font-medium"><span>{liveStep(run)}</span><span className="tabular">{formatDuration(run.duration_s)}</span></p> : null}
        <p>{run.summary}</p>
        {!run.active && run.duration_s ? <p className="tabular mt-1 text-meta text-text-muted">Took {formatDuration(run.duration_s)}.</p> : null}
        {run.active ? <p className="mt-1 text-meta text-text-muted">This page updates by itself. You can leave it, the run goes on.</p> : null}
        {run.notes ? <p className="mt-2 text-meta text-text-muted">Notes: {run.notes}</p> : null}
      </Card>
      <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
        <Card aria-labelledby="stages-heading" className="min-w-0">
          <h2 id="stages-heading" className="text-base font-medium">Stages</h2>
          {run.stages?.length ? <StageTimeline run={run} /> : <p className="mt-3 text-text-secondary">Nothing has started yet.</p>}
        </Card>
        <div className="flex min-w-0 flex-col gap-6"><Reasons run={run} /><AiUse run={run} /></div>
      </div>
      <Card aria-labelledby="run-sources-heading" className="mt-6">
        <h2 id="run-sources-heading" className="text-base font-medium">Sources{run.sources_total ? ` (${run.sources?.length ?? 0} of ${run.sources_total})` : ""}</h2>
        <SourcesTable run={run} />
      </Card>
    </>
  );
}

export default function RunPage() {
  const id = Number(useParams().runId);
  const valid = Number.isSafeInteger(id) && id > 0;
  const run = useRun(valid ? id : null);
  useAnnounceEnd(run.data);
  if (!valid || (run.error instanceof ApiError && run.error.status === 404)) return <NotFound />;
  return (
    <>
      <Link to="/activity" className="mb-3 inline-block text-sm text-accent-text underline">All runs</Link>
      {run.isError ? <ErrorNotice error={run.error} retry={() => void run.refetch()} /> : null}
      {run.isLoading ? <Skeleton className="h-56 w-full" /> : null}
      {run.data ? <RunView run={run.data} /> : null}
    </>
  );
}
