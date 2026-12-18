import { AiStep } from "./steps/AiStep";
import { ApolloStep } from "./steps/ApolloStep";
import { BoardsStep } from "./steps/BoardsStep";
import { CvStep } from "./steps/CvStep";
import { EnableStep } from "./steps/EnableStep";
import { GmailStep } from "./steps/GmailStep";
import { HuntStep } from "./steps/HuntStep";
import { PrivacyStep } from "./steps/PrivacyStep";
import { ScheduleStep } from "./steps/ScheduleStep";
import { SourcesStep } from "./steps/SourcesStep";

const SCREENS = [PrivacyStep, AiStep, ApolloStep, CvStep, HuntStep, ScheduleStep, SourcesStep, GmailStep, BoardsStep, EnableStep] as const;

export function StepScreen({ number }: { number: number }) {
  const Screen = SCREENS[number] ?? PrivacyStep;
  return <Screen />;
}
