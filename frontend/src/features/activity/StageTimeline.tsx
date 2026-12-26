import type { RunDetail, RunStage } from "@/api/generated/types";
import { formatDuration, STAGE_STATUS } from "./labels";
import { StateBadge } from "./RunStatusBadge";

function progressOf(stage: RunStage, run: RunDetail): { done: number; total: number; unit: string } | null {
  if (stage.name === "scan" && run.sources_total) return { done: run.sources?.length ?? 0, total: run.sources_total, unit: "sources" };
  return stage.jobs_total ? { done: stage.jobs_done ?? 0, total: stage.jobs_total, unit: "jobs" } : null;
}

function Stage({ stage, run }: { stage: RunStage; run: RunDetail }) {
  const progress = progressOf(stage, run);
  const failed = stage.jobs_failed ? `, ${stage.jobs_failed} failed` : "";
  return (
    <li className="flex flex-col gap-1 py-3" aria-current={stage.status === "running" ? "step" : undefined}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className={stage.status === "pending" ? "text-text-muted" : "font-medium"}>{stage.label}</span>
        <StateBadge {...STAGE_STATUS[stage.status]} busy={stage.status === "running"} />
        <span className="tabular ml-auto text-meta text-text-muted">{stage.status === "skipped" ? "" : formatDuration(stage.duration_s)}</span>
      </div>
      {stage.message ? <p className="text-text-secondary">{stage.message}</p> : null}
      {progress && stage.status !== "skipped" ? <p className="tabular text-meta text-text-muted">{progress.done} of {progress.total} {progress.unit}{failed}</p> : null}
      {progress && stage.status === "running" ? <progress aria-label={`${stage.label}: progress`} className="h-1.5 w-full accent-accent" value={progress.done} max={progress.total} /> : null}
      {stage.error_detail ? (
        <details className="text-meta text-text-muted">
          <summary className="cursor-pointer">Technical details</summary>
          <p className="mt-1 font-mono break-words">{stage.error_code ? `${stage.error_code}: ` : ""}{stage.error_detail}</p>
        </details>
      ) : null}
    </li>
  );
}

export function StageTimeline({ run }: { run: RunDetail }) {
  return (
    <ol aria-label="Stages" className="divide-y divide-border">
      {(run.stages ?? []).map((stage) => <Stage key={stage.name} stage={stage} run={run} />)}
    </ol>
  );
}
