import { useEffect, useRef, type ReactNode } from "react";
import { m } from "motion/react";
import { Button } from "@/components/ui/button";
import { useWizard } from "./controller";
import { STEPS } from "./steps";

interface StepFrameProps {
  number: number;
  intro?: ReactNode;
  children: ReactNode;
  /** Label of the primary button; omitted when a step has its own actions. */
  primary?: { label: string; onClick: () => void; disabled?: boolean };
  /** Shown for optional steps. */
  skip?: () => void;
  skipLabel?: string;
}

/** Heading (focused on arrival), error region, content, and the Back / Skip / Continue row. */
export function StepFrame({ number, intro, children, primary, skip, skipLabel = "Skip for now" }: StepFrameProps) {
  const { go, saving, error } = useWizard();
  const heading = useRef<HTMLHeadingElement>(null);
  const info = STEPS[number];
  useEffect(() => heading.current?.focus(), [number]);
  return (
    <m.section
      aria-labelledby="step-heading"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.18 }}
      className="flex flex-col gap-5"
    >
      <header>
        <h2 id="step-heading" ref={heading} tabIndex={-1} className="text-xl/7 font-medium outline-none">
          {info?.title}
        </h2>
        {intro ? <div className="mt-1 text-text-secondary">{intro}</div> : null}
      </header>
      {error ? (
        <p role="alert" className="rounded-card border border-danger bg-danger-bg p-3 text-danger">
          {error}
        </p>
      ) : null}
      {children}
      <footer className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
        {number > 0 ? (
          <Button variant="ghost" onClick={() => go(number - 1)}>
            Back
          </Button>
        ) : null}
        <span className="flex-1" />
        {skip && info?.optional ? (
          <Button variant="secondary" onClick={skip} disabled={saving}>
            {skipLabel}
          </Button>
        ) : null}
        {primary ? (
          <Button onClick={primary.onClick} disabled={primary.disabled || saving}>
            {saving ? "Saving" : primary.label}
          </Button>
        ) : null}
      </footer>
    </m.section>
  );
}
