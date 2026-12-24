import type { ReactNode } from "react";
import { useParams } from "react-router";
import { useSettings } from "@/api/hooks";
import { PageHeader } from "@/components/app/primitives";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { friendlyError } from "@/lib/friendly-error";
import { useWizardState } from "./api";
import { WizardProvider } from "./controller";
import { Stepper } from "./Stepper";
import { completedSteps, furthestStep, LAST_STEP } from "./steps";
import { AiStep } from "./steps/AiStep";
import { ApolloStep } from "./steps/ApolloStep";
import { BoardsStep } from "./steps/BoardsStep";
import { CvStep } from "./steps/CvStep";
import { FinishStep } from "./steps/FinishStep";
import { GmailStep } from "./steps/GmailStep";
import { HuntStep } from "./steps/HuntStep";
import { ScheduleStep } from "./steps/ScheduleStep";
import { SourcesStep } from "./steps/SourcesStep";
import { WelcomeStep } from "./steps/WelcomeStep";

/** Indexed by step number. */
const SCREENS: ReadonlyArray<() => ReactNode> = [WelcomeStep, AiStep, ApolloStep, CvStep, HuntStep, ScheduleStep, SourcesStep, GmailStep, BoardsStep, FinishStep];

/** The first-run wizard, mounted at /setup/*. The rest of the path is the step number; without one it resumes where the user left. */
export default function WizardRoutes() {
  const wizard = useWizardState();
  const settings = useSettings();
  const path = useParams()["*"] ?? "";
  const header = <PageHeader title="Set up your job search" description="About ten minutes. You can leave and come back: every step you finish is saved." />;
  const error = wizard.error ?? settings.error;

  if (!wizard.data || !settings.data) {
    return (
      <>
        {header}
        {error ? (
          <div role="alert" className="flex flex-wrap items-center gap-3 text-danger">
            <span>{friendlyError(error)}</span>
            <Button variant="secondary" onClick={() => { void wizard.refetch(); void settings.refetch(); }}>Try again</Button>
          </div>
        ) : <div role="status" aria-label="Loading setup"><Skeleton className="h-64 w-full" /></div>}
      </>
    );
  }
  const completed = completedSteps(wizard.data, settings.data);
  const asked = /^\d$/.test(path) ? Number(path) : (wizard.data.step ?? 0);
  // Never show a screen the API would refuse to save.
  const current = Math.min(asked, furthestStep(completed), LAST_STEP);
  const Screen = SCREENS[current]!;
  return (
    <WizardProvider state={wizard.data} settings={settings.data} completed={completed}>
      {header}
      <div className="grid gap-8 md:grid-cols-[16rem_1fr]">
        <Stepper current={current} completed={completed} />
        <div className="max-w-2xl min-w-0"><Screen key={current} /></div>
      </div>
    </WizardProvider>
  );
}
