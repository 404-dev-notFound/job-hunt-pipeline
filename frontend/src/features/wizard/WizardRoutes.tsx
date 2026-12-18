import { useParams } from "react-router";
import { ErrorNotice, PageHeader } from "@/components/app/primitives";
import { Skeleton } from "@/components/ui/misc";
import { useWizardState } from "./api";
import { WizardProvider } from "./controller";
import { StepScreen } from "./StepScreen";
import { Stepper } from "./Stepper";
import { furthestStep, LAST_STEP } from "./steps";

/** Mounted by the app router at /setup/*; the splat holds the step number. */
export default function WizardRoutes() {
  const wizard = useWizardState();
  const splat = useParams()["*"];
  if (wizard.isPending) return <Skeleton className="h-64 w-full" role="status" aria-label="Loading setup" />;
  if (wizard.isError) return <ErrorNotice error={wizard.error} retry={() => void wizard.refetch()} />;
  const state = wizard.data;
  const completed = state.completed_steps ?? [];
  const asked = Number(splat);
  const requested = Number.isInteger(asked) && asked >= 0 && asked <= LAST_STEP ? asked : (state.step ?? 0);
  // Never show a screen the server would refuse to save (the first unfinished required step is the limit).
  const current = Math.min(requested, furthestStep(completed));
  return (
    <WizardProvider state={state}>
      <PageHeader title="Set up your job search" description="About ten minutes. You can leave and come back: your progress is saved." />
      <div className="grid gap-8 md:grid-cols-[16rem_1fr]">
        <Stepper current={current} completed={completed} />
        <div className="max-w-2xl">
          <StepScreen number={current} />
        </div>
      </div>
    </WizardProvider>
  );
}

