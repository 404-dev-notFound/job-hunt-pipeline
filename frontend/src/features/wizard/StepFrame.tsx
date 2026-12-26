import { m } from "motion/react";
import { useEffect, useRef, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { useWizard } from "./controller";
import { STEPS } from "./steps";

interface StepFrameProps {
  number: number;
  intro: string;
  children: ReactNode;
  /** `editLabel` replaces "Save changes" when setup was finished before. */
  primary: { label: string; editLabel?: string; onClick: () => void; disabled?: boolean };
  /** Why the main button is off, in words. */
  hint?: string | null;
  /** Skipping only makes sense on the way through setup; `editLabel` keeps the button when it also changes a setting. */
  skip?: { label: string; editLabel?: string; onClick: () => void };
}

/** One wizard screen: heading, content, error and the back / skip / continue row. Focus moves to the heading on a step change. */
export function StepFrame({ number, intro, children, primary, hint, skip }: StepFrameProps) {
  const { editing, go, leave, saving, error, shownStep } = useWizard();
  const skipLabel = editing ? skip?.editLabel : skip?.label;
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (shownStep.current !== null && shownStep.current !== number) heading.current?.focus();
    shownStep.current = number;
  }, [number, shownStep]);

  return (
    // Slides and fades in. MotionConfig (lib/preferences) drops the slide when reduced motion is on.
    <m.section data-wizard-step={number} aria-labelledby="step-heading" initial={{ opacity: 0, x: 16 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 0.2, ease: [0.2, 0, 0, 1] }} className="flex flex-col gap-6">
      <div>
        <h2 id="step-heading" ref={heading} tabIndex={-1} className="text-xl/7 font-medium">{STEPS[number]!.title}</h2>
        <p className="mt-1 text-text-secondary">{intro}</p>
      </div>
      {children}
      {error ? <p role="alert" className="rounded-card border border-danger bg-danger-bg p-3 text-danger">{error}</p> : null}
      <div className="flex flex-wrap items-center gap-3 border-t border-border pt-4">
        {editing ? <Button variant="ghost" onClick={leave} disabled={saving}>Back to setup</Button> : number > 0 ? <Button variant="ghost" onClick={() => go(number - 1)} disabled={saving}>Back</Button> : null}
        <div className="ml-auto flex flex-wrap items-center gap-3">
          {skip && skipLabel ? <Button variant="secondary" onClick={skip.onClick} disabled={saving}>{skipLabel}</Button> : null}
          <Button onClick={primary.onClick} disabled={primary.disabled || saving} aria-describedby={hint ? "step-hint" : undefined}>{saving ? "Saving" : editing ? (primary.editLabel ?? "Save changes") : primary.label}</Button>
        </div>
        {hint ? <p id="step-hint" className="w-full text-right text-meta text-text-muted">{hint}</p> : null}
      </div>
    </m.section>
  );
}
