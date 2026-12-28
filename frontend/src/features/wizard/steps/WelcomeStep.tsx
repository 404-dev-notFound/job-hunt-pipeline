import { useState } from "react";
import { Label } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Checkbox } from "@/components/ui/switch";
import { useWizard } from "../controller";
import { NEVER_DOES, PRIVACY_POINTS, PRIVACY_VERSION } from "../privacy";
import { StepFrame } from "../StepFrame";

export function WelcomeStep() {
  const { completed, finish } = useWizard();
  const [ack, setAck] = useState(completed.includes(0));
  return (
    <StepFrame
      number={0}
      intro="This app finds job postings, scores them against your CV and prepares application documents for you to review."
      primary={{ label: "Continue", editLabel: "Done", disabled: !ack, onClick: () => void finish(0, { privacy: { acknowledged: true, version: PRIVACY_VERSION } }) }}
      hint={ack ? null : "Tick the box to continue."}
    >
      <Card aria-labelledby="never-heading">
        <h3 id="never-heading" className="text-base font-medium">Applications and outreach</h3>
        <ul className="mt-2 flex list-disc flex-col gap-2 pl-5">{NEVER_DOES.map((point) => <li key={point}>{point}</li>)}</ul>
      </Card>
      <Card aria-labelledby="privacy-heading">
        <h3 id="privacy-heading" className="text-base font-medium">Your privacy</h3>
        <ul className="mt-2 flex list-disc flex-col gap-2 pl-5">{PRIVACY_POINTS.map((point) => <li key={point}>{point}</li>)}</ul>
      </Card>
      <div className="flex items-start gap-3">
        <Checkbox id="privacy-ack" checked={ack} onCheckedChange={(checked) => setAck(checked === true)} />
        <Label htmlFor="privacy-ack">I have read this and I understand it.</Label>
      </div>
    </StepFrame>
  );
}
