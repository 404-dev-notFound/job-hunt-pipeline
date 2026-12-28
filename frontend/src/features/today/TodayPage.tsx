import { Play } from "lucide-react";
import { Link, Navigate } from "react-router";
import { useJobs, useSchedule, useSettings, useUsage } from "@/api/hooks";
import type { Job } from "@/api/generated/types";
import { EmptyState, ErrorNotice, EvidenceLine, PageHeader, ScoreMeter, StatusPill } from "@/components/app/primitives";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, Skeleton } from "@/components/ui/misc";
import { BoardAttribution } from "@/features/sources/BoardAttribution";
import { useStartRun } from "@/features/activity/use-start-run";
import { isFinished, isFirstVisit } from "@/features/wizard/steps";
import { formatDateTime, formatUsd, jobTitle } from "@/lib/jobs";

const WEEK_MS = 7 * 24 * 60 * 60 * 1000;
const byScore = (a: Job, b: Job) => (b.score_5 ?? -1) - (a.score_5 ?? -1);

function todayLabel(): string {
  return new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
}

function NextBestAction({ job }: { job: Job }) {
  return (
    <Card aria-labelledby="next-action" className="border-accent">
      <h2 id="next-action" className="text-base font-medium">Next best action</h2>
      <p className="mt-3 text-xl/7 font-medium">{jobTitle(job)}</p>
      <p className="text-text-secondary">{[job.location, job.work_mode].filter(Boolean).join(", ")}</p>
      <div className="mt-3"><ScoreMeter score={job.score_5} /></div>
      {job.fit_summary ? <p className="mt-2">{job.fit_summary}</p> : null}
      <EvidenceLine>Open the job to see the quotes behind this score.</EvidenceLine>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Link className={buttonVariants()} to={`/jobs/${job.job_id}`}>Review the prepared documents</Link>
      </div>
      <p className="mt-3 text-meta text-text-muted">Nothing is sent until you send it yourself.</p>
    </Card>
  );
}

export default function TodayPage() {
  const jobs = useJobs();
  const schedule = useSchedule();
  const settings = useSettings();
  const usage = useUsage();
  const { start: startRun, isPending: starting, queued } = useStartRun();

  const items = jobs.data?.items ?? [];
  const ready = items.filter((j) => j.status === "Ready to review").sort(byScore);
  const weekAgo = Date.now() - WEEK_MS;
  const appliedThisWeek = items.filter((j) => j.applied_at && new Date(j.applied_at).getTime() >= weekAgo).length;
  const interviews = items.filter((j) => j.status === "Interview").length;
  const followUps = items.filter((j) => j.follow_up_due && new Date(j.follow_up_due).getTime() <= Date.now()).length;
  const wizardDone = isFinished(settings.data?.wizard ?? {});

  if (isFirstVisit(settings.data)) return <Navigate to="/setup" replace />;

  return (
    <>
      <PageHeader
        title={todayLabel()}
        description={schedule.data ? `Last scan ${formatDateTime(schedule.data.last_run_at) || "never"}, next ${formatDateTime(schedule.data.next_run_at) || "not scheduled"}` : undefined}
        actions={
          <>
            <Button variant="secondary" onClick={() => startRun(true)} disabled={starting}>Dry run</Button>
            <Button onClick={() => startRun(false)} disabled={starting}><Play aria-hidden />Run scan now</Button>
          </>
        }
      />
      {queued ? (
        <p role="note" className="mb-6 rounded-card border border-border bg-accent-subtle p-4 text-accent-text">
          Run {queued.id} was added to the queue. <Link className="font-medium underline" to={`/activity/${queued.id}`}>See what it is doing</Link>
        </p>
      ) : null}
      {settings.data && !wizardDone ? (
        <div role="note" className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-card border border-border bg-accent-subtle p-4 text-accent-text">
          <span>Setup is not finished. Scans need an AI key and confirmed CV facts.</span>
          <Link className={buttonVariants({ variant: "secondary", size: "sm" })} to="/setup">Continue setup</Link>
        </div>
      ) : null}
      {jobs.isError ? <ErrorNotice error={jobs.error} retry={() => void jobs.refetch()} /> : null}
      {jobs.isLoading ? <Skeleton className="h-56 w-full" /> : null}
      {jobs.data ? (
        <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
          <div className="flex flex-col gap-6">
            {ready[0] ? (
              <NextBestAction job={ready[0]} />
            ) : (
              <EmptyState title="Nothing is waiting for review" description="New postings appear here after the next scan." action={<Link className={buttonVariants({ variant: "secondary" })} to="/jobs">Open the pipeline</Link>} />
            )}
            <section aria-labelledby="new-jobs">
              <h2 id="new-jobs" className="mb-2 text-base font-medium">Ready to review ({ready.length})</h2>
              <BoardAttribution jobs={ready} />
              <ul className="divide-y divide-border rounded-card border border-border bg-surface">
                {ready.map((job) => (
                  <li key={job.job_id}>
                    <Link to={`/jobs/${job.job_id}`} className="flex min-h-10 flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 hover:bg-surface-2">
                      <ScoreMeter score={job.score_5} className="w-28" />
                      <span className="min-w-0 flex-1 truncate font-medium">{jobTitle(job)}</span>
                      <span className="text-text-secondary">{job.location}</span>
                      <StatusPill status={job.status} />
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          </div>
          <aside className="flex flex-col gap-6" aria-label="Summary">
            <Card aria-labelledby="week">
              <h2 id="week" className="text-base font-medium">This week</h2>
              <dl className="mt-3 grid grid-cols-[1fr_auto] gap-y-2">
                <dt className="text-text-secondary">Applied</dt><dd className="tabular font-medium">{appliedThisWeek}</dd>
                <dt className="text-text-secondary">Interviews</dt><dd className="tabular font-medium">{interviews}</dd>
                <dt className="text-text-secondary">Follow-ups due</dt><dd className="tabular font-medium">{followUps}</dd>
              </dl>
            </Card>
            <Card aria-labelledby="spend">
              <h2 id="spend" className="text-base font-medium">AI spend (estimate)</h2>
              {usage.data ? (
                <p className="mt-3 tabular">{formatUsd(usage.data.today_usd)} today, {formatUsd(usage.data.month_usd)} this month</p>
              ) : <Skeleton className="mt-3 h-5 w-40" />}
              <EvidenceLine>Estimates only. Your provider console is the source of truth.</EvidenceLine>
            </Card>
          </aside>
        </div>
      ) : null}
    </>
  );
}
