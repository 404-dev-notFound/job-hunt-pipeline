import { Check } from "lucide-react";
import { Link } from "react-router";
import { cn } from "@/lib/utils";
import { furthestStep, STEPS } from "./steps";

/** Ordered list of the ten screens. Steps beyond the first unfinished required step are shown but not linked. */
export function Stepper({ current, completed }: { current: number; completed: readonly number[] }) {
  const reach = furthestStep(completed);
  return (
    <nav aria-label="Setup steps">
      <p className="mb-2 text-meta text-text-muted md:hidden">
        Step {current + 1} of {STEPS.length}: {STEPS[current]?.title}
      </p>
      <ol className="hidden flex-col gap-1 md:flex">
        {STEPS.map((step) => {
          const isCurrent = step.number === current;
          const isDone = completed.includes(step.number);
          const reachable = step.number <= reach;
          const label = (
            <>
              <span
                aria-hidden
                className={cn(
                  "flex size-6 shrink-0 items-center justify-center rounded-full border text-meta tabular",
                  isDone ? "border-accent bg-accent text-on-accent" : "border-border-strong text-text-secondary",
                )}
              >
                {isDone ? <Check className="size-3.5" /> : step.number + 1}
              </span>
              <span className="flex flex-col text-left">
                <span>{step.title}</span>
                <span className="text-meta text-text-muted">
                  {isDone ? "Done" : step.optional ? "Optional" : "Required"}
                </span>
              </span>
            </>
          );
          const base = "flex items-center gap-3 rounded-control px-2 py-1.5 text-sm";
          return (
            <li key={step.number}>
              {reachable ? (
                <Link to={`/setup/${step.number}`} aria-current={isCurrent ? "step" : undefined} className={cn(base, isCurrent ? "bg-accent-subtle font-medium" : "hover:bg-surface-2")}>
                  {label}
                </Link>
              ) : (
                <span aria-disabled="true" className={cn(base, "text-text-muted")}>
                  {label}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
