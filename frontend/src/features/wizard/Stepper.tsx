import { Check, Lock } from "lucide-react";
import { Link } from "react-router";
import { cn } from "@/lib/utils";
import { furthestStep, LAST_STEP, STEPS } from "./steps";

const row = "flex min-h-9 items-center gap-3 rounded-control px-2.5 text-sm";

/** Progress plus the list of screens. Screens the API would not accept yet are shown, but are not links. */
export function Stepper({ current, completed, editing }: { current: number; completed: readonly number[]; editing: boolean }) {
  const limit = editing ? LAST_STEP : furthestStep(completed);
  return (
    <nav aria-label="Setup steps">
      {editing ? null : (
        <>
          <p id="setup-progress" className="text-meta text-text-muted">
            Step {current + 1} of {STEPS.length}, {completed.length} done
          </p>
          <div role="progressbar" aria-labelledby="setup-progress" aria-valuemin={0} aria-valuemax={STEPS.length} aria-valuenow={completed.length} className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-2">
            <div className="h-full origin-left bg-accent transition-transform duration-[var(--dur-slow)] ease-[var(--ease)]" style={{ transform: `scaleX(${completed.length / STEPS.length})` }} />
          </div>
        </>
      )}
      <ol className="mt-4 hidden flex-col gap-1 md:flex">
        {STEPS.map((step) => {
          const done = completed.includes(step.number);
          const content = (
            <>
              <span aria-hidden className={cn("flex size-5 shrink-0 items-center justify-center rounded-full border border-border-strong text-meta tabular", done && "border-success text-success")}>
                {done ? <Check className="size-3" /> : step.number > limit ? <Lock className="size-3" /> : step.number + 1}
              </span>
              <span>
                {step.title}
                {step.optional ? <span className="text-meta text-text-muted"> (optional)</span> : null}
                {done ? <span className="sr-only">, done</span> : null}
              </span>
            </>
          );
          return (
            <li key={step.key}>
              {step.number <= limit ? (
                <Link to={`/setup/${step.number}`} aria-current={step.number === current ? "step" : undefined} className={cn(row, "text-text-secondary hover:bg-surface-2", step.number === current && "bg-surface-2 font-medium text-text")}>
                  {content}
                </Link>
              ) : (
                <span className={cn(row, "text-text-muted")}>{content}<span className="sr-only">, locked until the earlier steps are done</span></span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
