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
import { SetupOverview } from "./SetupOverview";
import { completedSteps, furthestStep, isFinished, LAST_STEP } from "./steps";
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

/**
 * Setup, mounted at /setup/*. The rest of the path is the step number. Without one it resumes where the user left, or, once
 * setup is finished, shows the overview from which every single step can be changed.
 */
export default function WizardRoutes() {
  const wizard = useWizardState();
  const settings = useSettings();
  const path = useParams()["*"] ?? "";
  const editing = wizard.data !== undefined && isFinished(wizard.data);
  const header = editing
    ? <PageHeader title="Setup" description="Change what you chose when you set up the app." />
    : <PageHeader title="Set up your job search" description="About ten minutes. You can leave and come back: every step you finish is saved." />;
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
  const step = /^\d$/.test(path) ? Number(path) : null;
  if (editing && step === null) return <>{header}<SetupOverview /></>;
  // On the way through setup, never show a screen the API would refuse to save. Afterwards each step can be saved on its own.
  const current = Math.min(step ?? wizard.data.step ?? 0, editing ? LAST_STEP : furthestStep(completed));
  const Screen = SCREENS[current]!;
  return (
    <WizardProvider state={wizard.data} settings={settings.data} completed={completed}>
      {header}
      <div className="grid gap-8 md:grid-cols-[16rem_1fr]">
        <Stepper current={current} completed={completed} editing={editing} />
        <div className="max-w-2xl min-w-0"><Screen key={current} /></div>
      </div>
    </WizardProvider>
  );
}
