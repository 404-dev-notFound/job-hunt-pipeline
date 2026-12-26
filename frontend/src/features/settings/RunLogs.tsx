import { ChevronRight } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useNetworkLog, useRunNetwork, useRuns } from "@/api/hooks";
import type { RunNetworkHost, RunSummary } from "@/api/generated/types";
import { ErrorNotice } from "@/components/app/primitives";
import { Card, Skeleton, Table, Td, Th } from "@/components/ui/misc";
import { formatDuration, RUN_STATUS } from "@/features/activity/labels";
import { StateBadge } from "@/features/activity/RunStatusBadge";
import { formatDateTime } from "@/lib/jobs";

const PURPOSE: Record<RunNetworkHost["purpose"], string> = { job_source: "Job source", ai: "AI", apollo: "Apollo", gmail: "Gmail", rss: "Alerts feed", update: "Update check" };
const formatBytes = (bytes: number): string => (bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);

/** One collapsible group. What is inside is only rendered, and so only loaded, while it is open. */
function Group({ title, children }: { title: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <li className="py-1">
      <button type="button" aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => setOpen((v) => !v)} className="flex min-h-10 w-full flex-wrap items-center gap-x-3 gap-y-1 rounded-control px-2 text-left hover:bg-surface-2">
        <ChevronRight aria-hidden className={`size-4 transition-transform duration-[var(--dur-fast)] ease-[var(--ease)] ${open ? "rotate-90" : ""}`} />
        {title}
      </button>
      {open ? <div id={id} className="px-2 py-2">{children}</div> : null}
    </li>
  );
}

function RunHosts({ run }: { run: RunSummary }) {
  const hosts = useRunNetwork(run.id);
  const total = (hosts.data ?? []).reduce((n, h) => n + h.requests, 0);
  return (
    <>
      <p className="mb-2 text-text-secondary">{run.summary} <Link className="text-accent-text underline" to={`/activity/${run.id}`}>Open run {run.id}</Link></p>
      {hosts.isError ? <ErrorNotice error={hosts.error} retry={() => void hosts.refetch()} /> : null}
      {hosts.isLoading ? <Skeleton className="h-10 w-full" /> : null}
      {hosts.data?.length === 0 ? <p>No outside connections in this run.</p> : null}
      {hosts.data?.length ? (
        <>
          <p className="tabular mb-2 text-meta text-text-muted">{total.toLocaleString("en-GB")} connections, {hosts.data.length === 1 ? "1 host" : `${hosts.data.length} hosts`}</p>
          <Table aria-label={`Connections of run ${run.id}`}>
            <thead><tr><Th>Host</Th><Th>Purpose</Th><Th>Connections</Th><Th>Failed</Th><Th>Received</Th></tr></thead>
            <tbody>
              {hosts.data.map((h) => (
                <tr key={`${h.component}-${h.host}-${h.purpose}`}><Td className="font-mono">{h.host}</Td><Td>{PURPOSE[h.purpose]}</Td><Td className="tabular">{h.requests}</Td><Td className="tabular">{h.failed}</Td><Td className="tabular whitespace-nowrap">{formatBytes(h.bytes)}</Td></tr>
              ))}
            </tbody>
          </Table>
        </>
      ) : null}
    </>
  );
}

function OtherConnections() {
  const log = useNetworkLog();
  if (log.isError) return <ErrorNotice error={log.error} retry={() => void log.refetch()} />;
  if (log.isLoading) return <Skeleton className="h-10 w-full" />;
  if (!log.data?.length) return <p>No connections outside of runs.</p>;
  return (
    <Table aria-label="Outbound connections">
      <thead><tr><Th>Time</Th><Th>Host</Th><Th>Purpose</Th><Th>Answer</Th><Th>Received</Th></tr></thead>
      <tbody>
        {log.data.map((e, i) => (
          <tr key={i}><Td className="tabular whitespace-nowrap">{formatDateTime(e.ts)}</Td><Td className="font-mono">{e.host}</Td><Td>{PURPOSE[e.purpose]}</Td><Td>{e.status}</Td><Td className="tabular whitespace-nowrap">{formatBytes(e.bytes)}</Td></tr>
        ))}
      </tbody>
    </Table>
  );
}

export function RunLogs() {
  const runs = useRuns();
  return (
    <Card aria-labelledby="network-heading">
      <h2 id="network-heading" className="text-base font-medium">Log by run</h2>
      <p className="mt-1 text-text-secondary">Outside connections this app made in each run, by host only. Two cases are not listed: the first check of a careers page you add, and a pasted link that could not be loaded. This screen never calls anything outside this computer.</p>
      {runs.isError ? <ErrorNotice error={runs.error} retry={() => void runs.refetch()} /> : null}
      {runs.data?.length === 0 ? <p className="mt-3">No runs yet.</p> : null}
      <ul className="mt-3 divide-y divide-border">
        {(runs.data ?? []).map((run) => (
          <Group key={run.id} title={<><span className="font-medium">Run {run.id}</span><span className="tabular text-text-secondary">{formatDateTime(run.started_at) || "not started"}</span><StateBadge {...RUN_STATUS[run.status]} busy={run.status === "running"} /><span className="tabular text-meta text-text-muted">{formatDuration(run.duration_s)}</span></>}>
            <RunHosts run={run} />
          </Group>
        ))}
        <Group title={<><span className="font-medium">Outside of runs</span><span className="text-text-secondary">Key tests, pasted links, mail and alerts you checked yourself</span></>}><OtherConnections /></Group>
      </ul>
      <Link className="mt-3 inline-block text-accent-text underline" to="/activity">See all runs in Activity</Link>
    </Card>
  );
}
