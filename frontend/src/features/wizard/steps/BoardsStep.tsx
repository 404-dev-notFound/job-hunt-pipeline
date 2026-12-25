import { useState } from "react";
import { Link } from "react-router";
import { Label } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Checkbox, Switch } from "@/components/ui/switch";
import { tiersBlock } from "../api";
import { useWizard } from "../controller";
import { StepFrame } from "../StepFrame";

const STEP = 8;

export function BoardsStep() {
  const { block, finish, settings } = useWizard();
  const tiers = settings.sources_tiers ?? {};
  const [on, setOn] = useState(tiers.t2 ?? false);
  const [ack, setAck] = useState(tiers.t2 ?? false);

  const save = () => {
    // Only the extension is offered here. The two riskier helpers keep whatever Settings says right now.
    void finish(STEP, {
      boards: { choice: "reviewed" },
      sources: ({ settings: live }) => ({ disabled_seed_ids: block("sources").disabled_seed_ids ?? [], ...tiersBlock(live.sources_tiers, { t2: on }) }),
    });
  };

  return (
    <StepFrame
      number={STEP}
      intro="Optional. A small browser extension can save a posting from a page you have open, on boards the app does not visit by itself."
      skip={{ label: "Skip the extension", onClick: () => void finish(STEP, { boards: { choice: "skipped" } }) }}
      primary={{ label: "Save and continue", disabled: on && !ack, onClick: save }}
      hint={on && !ack ? "Accept the warning to use the extension, or switch it off." : null}
    >
      <Card className="flex flex-col gap-4" aria-labelledby="extension-heading">
        <h3 id="extension-heading" className="text-base font-medium">Postings from your browser</h3>
        <div className="flex items-start gap-3">
          <Switch id="tier-t2" checked={on} onCheckedChange={setOn} aria-describedby="tier-t2-note" />
          <div>
            <Label htmlFor="tier-t2">Accept postings from the extension</Label>
            <p id="tier-t2-note" className="text-warning">Some sites forbid automated tools in their terms. You carry that risk.</p>
          </div>
        </div>
        {on ? (
          <>
            <div className="flex items-start gap-3">
              <Checkbox id="tier-t2-ack" checked={ack} onCheckedChange={(value) => setAck(value === true)} />
              <Label htmlFor="tier-t2-ack">I understand this and accept the risk.</Label>
            </div>
            <p className="text-text-secondary">To link it, install the extension from the project's extension folder, then create a connection token under Connections in <Link className="underline" to="/settings">Settings</Link>.</p>
          </>
        ) : null}
      </Card>
    </StepFrame>
  );
}
