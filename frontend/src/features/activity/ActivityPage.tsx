import { Play } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useRunList } from "@/api/hooks";
import type { RunSummary } from "@/api/generated/types";
import { EmptyState, ErrorNotice, PageHeader } from "@/components/app/primitives";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { formatDateTime } from "@/lib/jobs";
import { formatDuration, RUN_STATUS, TRIGGER } from "./labels";
import { StateBadge } from "./RunStatusBadge";
import { useStartRun } from "./use-start-run";

const FIRST_PAGE = 20;
const ALL = 100; // the most the API returns at once

function RunRow({ run }: { run: RunSummary }) {
  const facts = [
    TRIGGER[run.trigger],
    formatDateTime(run.started_at) || "not started yet",
    formatDuration(run.duration_s),
    run.dry_run ? "dry run" : "",
  ].filter(Boolean);
  return (
    <li>
      <Link to={`/activity/${run.id}`} className="flex flex-col gap-1 px-4 py-3 hover:bg-surface-2">
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="font-medium">Run {run.id}</span>
          <StateBadge {...RUN_STATUS[run.status]} busy={run.status === "running"} />
          <span className="tabular text-meta text-text-muted">{facts.join(", ")}</span>
        </span>
        <span className="text-text-secondary">{run.summary}</span>
      </Link>
    </li>
  );
}

export default function ActivityPage() {
  const [limit, setLimit] = useState(FIRST_PAGE);
  const runs = useRunList(limit);
  const navigate = useNavigate();
  const { start, isPending } = useStartRun();
  const active = runs.data?.find((run) => run.status === "queued" || run.status === "running");
  const startNow = () => start(false, (id) => void navigate(`/activity/${id}`));

  return (
    <>
      <PageHeader
        title="Activity"
        description="What the app did in each run, and what it is doing now."
        actions={<Button onClick={startNow} disabled={isPending || Boolean(active)}><Play aria-hidden />{active ? "A run is in progress" : "Run scan now"}</Button>}
      />
      {runs.isError ? <ErrorNotice error={runs.error} retry={() => void runs.refetch()} /> : null}
      {runs.isLoading ? <Skeleton className="h-56 w-full" /> : null}
      {runs.data?.length === 0 ? <EmptyState title="No runs yet" description="Start a scan, or switch on the schedule in Settings. Each run is listed here with everything it did." /> : null}
      {runs.data?.length ? (
        <ul aria-label="Runs" className="divide-y divide-border rounded-card border border-border bg-surface">
          {runs.data.map((run) => <RunRow key={run.id} run={run} />)}
        </ul>
      ) : null}
      {runs.data?.length === limit && limit < ALL ? (
        <Button variant="secondary" className="mt-4" onClick={() => setLimit(ALL)}>Show older runs</Button>
      ) : null}
    </>
  );
}
