import { Check, CircleDot, CircleX, Lock, TriangleAlert, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Badge } from "@/components/ui/misc";
import { STATUS_TONE, type JobStatus } from "@/lib/jobs";
import { cn } from "@/lib/utils";

const SEGMENTS = 5;

/** Score as tabular numerals plus a five-segment meter; never colour alone (brief 5.1). */
export function ScoreMeter({ score, className }: { score: number | null | undefined; className?: string }) {
  if (score === null || score === undefined) {
    return <span className={cn("text-meta text-text-muted", className)}>Not scored</span>;
  }
  const filled = Math.round(score);
  return (
    <span className={cn("inline-flex items-center gap-2", className)}>
      <span className="tabular font-medium">{score.toFixed(1)}</span>
      <span className="sr-only">out of 5</span>
      <span aria-hidden className="flex gap-0.5">
        {Array.from({ length: SEGMENTS }, (_, i) => (
          <span key={i} className={cn("h-3 w-2 rounded-[2px]", i < filled ? "bg-accent" : "bg-surface-2 ring-1 ring-border-strong ring-inset")} />
        ))}
      </span>
    </span>
  );
}

const STATUS_ICON: Partial<Record<JobStatus, LucideIcon>> = {
  "Ready to review": CircleDot,
  Applied: Check,
  Interview: Check,
  Offer: Check,
  Rejected: CircleX,
  "Below threshold": TriangleAlert,
};

/** Word plus icon, so a status is never colour alone. */
export function StatusPill({ status }: { status: JobStatus }) {
  const Icon = STATUS_ICON[status];
  return (
    <Badge tone={STATUS_TONE[status]}>
      {Icon ? <Icon className="size-3" aria-hidden /> : null}
      {status}
    </Badge>
  );
}

/** The signature detail: one line of evidence beneath a score or suggestion. */
export function EvidenceLine({ children }: { children: ReactNode }) {
  return <p className="text-meta text-text-muted italic">{children}</p>;
}

export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-2xl/8 font-medium">{title}</h1>
        {description ? <p className="mt-1 text-text-secondary">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

/** Empty states carry real text and a real action; the optional illustration slot is decorative. */
export function EmptyState({ title, description, action, illustration }: { title: string; description?: string; action?: ReactNode; illustration?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-card border border-dashed border-border-strong px-6 py-10 text-center">
      {illustration ? <div aria-hidden>{illustration}</div> : null}
      <h2 className="text-base font-medium">{title}</h2>
      {description ? <p className="max-w-md text-text-secondary">{description}</p> : null}
      {action}
    </div>
  );
}

export function ErrorNotice({ error, retry }: { error: unknown; retry?: () => void }) {
  const message = error instanceof Error ? error.message : "Something went wrong.";
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-card border border-danger bg-danger-bg p-4 text-danger">
      <TriangleAlert className="size-4" aria-hidden />
      <span>{message}</span>
      {retry ? (
        <button type="button" onClick={retry} className="rounded-control border border-danger px-2 py-1 text-sm">
          Try again
        </button>
      ) : null}
    </div>
  );
}

export function LockedNote({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-center gap-1.5 text-meta text-text-muted">
      <Lock className="size-3" aria-hidden />
      {children}
    </p>
  );
}
