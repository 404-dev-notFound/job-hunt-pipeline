import { lazy, Suspense, useMemo } from "react";
import { useJobs, useRuns, useUsage } from "@/api/hooks";
import type { Job } from "@/api/generated/types";
import { BarList, ChartCard, type ChartRow } from "@/components/app/ChartCard";
import { ErrorNotice, PageHeader } from "@/components/app/primitives";
import { Card, Skeleton } from "@/components/ui/misc";
import { formatUsd } from "@/lib/jobs";

const FunnelView = lazy(() => import("./FunnelView"));

const AFTER_REVIEW = new Set(["Ready to review", "Applied", "Interview", "Offer", "Rejected"]);
const APPLIED = new Set(["Applied", "Interview", "Offer"]);

export function funnelRows(jobs: Job[]): ChartRow[] {
  return [
    { label: "Found", value: jobs.length },
    { label: "Scored", value: jobs.filter((j) => j.score_5 !== null && j.score_5 !== undefined).length },
    { label: "Worth a look", value: jobs.filter((j) => AFTER_REVIEW.has(j.status)).length },
    { label: "Applied", value: jobs.filter((j) => APPLIED.has(j.status) || Boolean(j.applied_at)).length },
    { label: "Interview", value: jobs.filter((j) => j.status === "Interview" || j.status === "Offer").length },
    { label: "Offer", value: jobs.filter((j) => j.status === "Offer").length },
  ];
}

const BINS: Array<[string, number, number]> = [["Under 3", 0, 3], ["3 to 3.5", 3, 3.5], ["3.5 to 4", 3.5, 4], ["4 to 4.5", 4, 4.5], ["4.5 and up", 4.5, 5.01]];
export function scoreRows(jobs: Job[]): ChartRow[] {
  return BINS.map(([label, lo, hi]) => ({ label, value: jobs.filter((j) => j.score_5 !== null && j.score_5 !== undefined && j.score_5 >= lo && j.score_5 < hi).length }));
}

export default function InsightsPage() {
  const jobs = useJobs();
  const runs = useRuns();
  const usage = useUsage();
  const funnel = useMemo(() => funnelRows(jobs.data?.items ?? []), [jobs.data]);
  const scores = useMemo(() => scoreRows(jobs.data?.items ?? []), [jobs.data]);
  const perRun: ChartRow[] = (runs.data ?? []).slice(0, 8).reverse().map((r) => ({ label: `Run ${r.id}`, value: r.counts?.new ?? 0 }));

  return (
    <>
      <PageHeader title="Insights" description="Where your search stands. Every chart has a table view." />
      {jobs.isError ? <ErrorNotice error={jobs.error} retry={() => void jobs.refetch()} /> : null}
      {jobs.isLoading ? <Skeleton className="h-64 w-full" /> : null}
      {jobs.data ? (
        <div className="grid gap-6 xl:grid-cols-2">
          <div className="xl:col-span-2">
            <ChartCard title="Pipeline funnel" valueLabel="Jobs" rows={funnel} summary={`${funnel[0]?.value ?? 0} jobs found, ${funnel[3]?.value ?? 0} applied, ${funnel[5]?.value ?? 0} offers.`}>
              <Suspense fallback={<Skeleton className="h-56 w-full" />}><FunnelView rows={funnel} /></Suspense>
            </ChartCard>
          </div>
          <ChartCard title="Fit score distribution" valueLabel="Jobs" rows={scores} summary={`${scores[3]!.value + scores[4]!.value} jobs score 4 or higher.`}>
            <BarList rows={scores} />
          </ChartCard>
          <ChartCard title="New postings per run" valueLabel="New postings" rows={perRun} summary={`The last ${perRun.length} runs found ${perRun.reduce((n, r) => n + r.value, 0)} new postings.`}>
            <BarList rows={perRun} />
          </ChartCard>
          <Card aria-labelledby="spend-heading">
            <h2 id="spend-heading" className="text-base font-medium">AI spend (estimate)</h2>
            {usage.data ? (
              <dl className="mt-3 grid grid-cols-[1fr_auto] gap-y-2">
                <dt className="text-text-secondary">Today</dt><dd className="tabular">{formatUsd(usage.data.today_usd)} of {formatUsd(usage.data.caps.usd_per_day ?? 0)}</dd>
                <dt className="text-text-secondary">This month</dt><dd className="tabular">{formatUsd(usage.data.month_usd)} of {formatUsd(usage.data.caps.usd_per_month ?? 0)}</dd>
              </dl>
            ) : <Skeleton className="mt-3 h-10 w-full" />}
            <p className="mt-2 text-meta text-text-muted">Estimates only. Your provider console is the source of truth.</p>
          </Card>
        </div>
      ) : null}
    </>
  );
}
