import { useState } from "react";
import { Link } from "react-router";
import { Checkbox } from "@/components/ui/switch";
import { Label } from "@/components/ui/input";
import { StepFrame } from "../StepFrame";
import { useWizard } from "../controller";
import { PRIVACY_POINTS, PRIVACY_VERSION } from "../privacy";

export function PrivacyStep() {
  const { block, commit } = useWizard();
  const saved = block("privacy");
  const [ack, setAck] = useState(saved.acknowledged === true && saved.version === PRIVACY_VERSION);
  return (
    <StepFrame
      number={0}
      intro="Before anything else, here is what this app does with your data."
      primary={{ label: "Continue", disabled: !ack, onClick: () => void commit(0, "privacy", { acknowledged: true, version: PRIVACY_VERSION }) }}
    >
      <ul className="flex list-disc flex-col gap-2 pl-5">
        {PRIVACY_POINTS.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
      <p className="text-text-secondary">
        You can see every outbound request in the <Link className="underline" to="/settings">network log</Link>.
      </p>
      <div className="flex items-start gap-3">
        <Checkbox id="privacy-ack" checked={ack} onCheckedChange={(v) => setAck(v === true)} />
        <Label htmlFor="privacy-ack">I have read this and I understand it.</Label>
      </div>
    </StepFrame>
  );
}
