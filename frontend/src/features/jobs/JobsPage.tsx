import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useJobs, usePatchJob } from "@/api/hooks";
import type { Job } from "@/api/generated/types";
import { ErrorNotice, PageHeader } from "@/components/app/primitives";
import { Checkbox } from "@/components/ui/switch";
import { Input, Label } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { BoardAttribution } from "@/features/sources/BoardAttribution";
import { BOARD_STATUSES, jobTitle, needsDescription, type JobStatus } from "@/lib/jobs";
import { Board } from "./Board";
import { JobsTable } from "./JobsTable";
import { ImportPosting } from "./ImportPosting";

const SEARCH_DEBOUNCE_MS = 250;
const NAMED_WAITING = 5;
const SCORE_OPTIONS = ["0", "3", "3.5", "4", "4.5"] as const;

export default function JobsPage() {
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "table" ? "table" : "board";
  const [search, setSearch] = useState(params.get("q") ?? "");
  const [query, setQuery] = useState(search);
  const [minScore, setMinScore] = useState<string>("0");
  const [showSystem, setShowSystem] = useState(false);
  const [mobileStatus, setMobileStatus] = useState<JobStatus>("Ready to review");
  const { announce } = useAnnouncer();

  useEffect(() => {
    const id = window.setTimeout(() => setQuery(search.trim()), SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(id);
  }, [search]);

  const jobs = useJobs({ q: query || undefined, min_score: Number(minScore) > 0 ? Number(minScore) : undefined });
  const patch = usePatchJob();
  const waiting = (jobs.data?.items ?? []).filter(needsDescription);

  const move = (job: Job, status: JobStatus) => {
    patch.mutate(
      { id: job.job_id, patch: { status: status as Exclude<JobStatus, "Needs scoring" | "Queued" | "Below threshold" | "Ready to review"> } },
      {
        onSuccess: () => announce(`Moved ${jobTitle(job)} to ${status}.`),
        onError: (error) => announce(`Could not move ${jobTitle(job)}: ${error.message}`),
      },
    );
  };

  return (
    <>
      <PageHeader
        title="Jobs"
        actions={
          <div role="group" aria-label="View" className="inline-flex h-9 items-center gap-1 rounded-control bg-surface-2 p-1">
            {(["board", "table"] as const).map((v) => (
              <button
                key={v}
                type="button"
                aria-pressed={view === v}
                onClick={() => setParams((prev) => { const next = new URLSearchParams(prev); next.set("view", v); return next; })}
                className="inline-flex h-7 items-center rounded-chip px-3 text-sm font-medium text-text-secondary aria-pressed:bg-surface aria-pressed:text-text"
              >
                {v === "board" ? "Board" : "Table"}
              </button>
            ))}
          </div>
        }
      />
      <ImportPosting />
      <div role="search" className="mb-4 flex flex-wrap items-end gap-4">
        <div className="relative">
          <Label htmlFor="job-search" className="sr-only">Search jobs</Label>
          <Search className="pointer-events-none absolute top-2.5 left-3 size-4 text-text-muted" aria-hidden />
          <Input id="job-search" className="w-64 pl-9" placeholder="Search jobs" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="min-score">Fit at least</Label>
          <Select value={minScore} onValueChange={setMinScore}>
            <SelectTrigger id="min-score"><SelectValue /></SelectTrigger>
            <SelectContent>
              {SCORE_OPTIONS.map((s) => <SelectItem key={s} value={s}>{s === "0" ? "Any score" : s}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        {view === "board" ? (
          <div className="flex items-center gap-2">
            <Checkbox id="show-system" checked={showSystem} onCheckedChange={(v) => setShowSystem(v === true)} />
            <Label htmlFor="show-system">Show pipeline stages</Label>
          </div>
        ) : null}
        {view === "board" ? (
          <div className="flex flex-col gap-1 md:hidden">
            <Label htmlFor="mobile-status">Column</Label>
            <Select value={mobileStatus} onValueChange={(v) => setMobileStatus(v as JobStatus)}>
              <SelectTrigger id="mobile-status"><SelectValue /></SelectTrigger>
              <SelectContent>{BOARD_STATUSES.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}</SelectContent>
            </Select>
          </div>
        ) : null}
      </div>
      {jobs.isError ? <ErrorNotice error={jobs.error} retry={() => void jobs.refetch()} /> : null}
      {jobs.isLoading ? <Skeleton className="h-64 w-full" /> : null}
      {waiting.length > 0 ? (
        <section aria-labelledby="needs-text" className="mb-4 rounded-card border border-border bg-surface p-3">
          <h2 id="needs-text" className="font-medium">{waiting.length === 1 ? "1 job needs" : `${waiting.length} jobs need`} a description</h2>
          <ul className="mt-1 flex flex-col gap-1">
            {waiting.slice(0, NAMED_WAITING).map((job) => (
              <li key={job.job_id}><Link className="font-medium text-accent-text underline" to={`/jobs/${job.job_id}`}>{jobTitle(job)}</Link> <span className="text-text-secondary">{job.fit_summary}</span></li>
            ))}
          </ul>
          {waiting.length > NAMED_WAITING ? <p className="mt-1 text-text-secondary">All of them are under Needs scoring (Show pipeline stages).</p> : null}
        </section>
      ) : null}
      {jobs.data ? <BoardAttribution jobs={jobs.data.items} /> : null}
      {jobs.data && view === "board" ? <Board jobs={jobs.data.items} showSystem={showSystem} mobileStatus={mobileStatus} onMove={move} /> : null}
      {jobs.data && view === "table" ? <JobsTable jobs={jobs.data.items} onMove={move} /> : null}
    </>
  );
}
