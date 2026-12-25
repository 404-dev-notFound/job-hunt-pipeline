import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { useWizard } from "../controller";
import { useScheduleAnswers, type ScheduleAnswers } from "../schedule-answers";
import { StepFrame } from "../StepFrame";

const STEP = 5;
const SLOT = /^([01]\d|2[0-3]):[0-5]\d$/;
const MAX_SLOTS = 8;
const MAX_CATCH_UP_H = 48;
const PRESETS: ReadonlyArray<readonly [string, string]> = [["Once a day", "08:00"], ["Twice a day", "08:00, 18:00"], ["Every 4 hours", "06:00, 10:00, 14:00, 18:00, 22:00"]];

const localZone = (): string => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
function isZone(name: string): boolean {
  try {
    return Boolean(new Intl.DateTimeFormat("en", { timeZone: name }));
  } catch {
    return false;
  }
}
export const parseSlots = (text: string): string[] | null => {
  const slots = text.split(",").map((s) => s.trim()).filter(Boolean);
  return slots.length > 0 && slots.length <= MAX_SLOTS && slots.every((s) => SLOT.test(s)) && new Set(slots).size === slots.length ? slots : null;
};

export function ScheduleStep() {
  const answers = useScheduleAnswers();
  // The form starts from the answers once they are known and is not rebuilt while the user types.
  return answers.ready ? <ScheduleForm answers={answers} /> : <StepFrame number={STEP} intro="Reading your current schedule." primary={{ label: "Continue", disabled: true, onClick: () => undefined }}><p role="status" className="text-text-muted">Loading schedule</p></StepFrame>;
}

function ScheduleForm({ answers }: { answers: ScheduleAnswers }) {
  const { finish } = useWizard();
  const [times, setTimes] = useState(answers.slot_times ? answers.slot_times.join(", ") : "08:00, 18:00");
  const [zone, setZone] = useState(answers.tz ?? localZone);
  const [catchUp, setCatchUp] = useState(String(answers.catch_up_window_h ?? 12));
  const slots = parseSlots(times);
  const zoneOk = isZone(zone.trim());
  const catchUpOk = /^\d{1,2}$/.test(catchUp) && Number(catchUp) <= MAX_CATCH_UP_H;

  return (
    <StepFrame
      number={STEP}
      intro="Choose when the app should look for new jobs. Nothing runs by itself until you switch it on in the last step."
      primary={{ label: "Continue", disabled: !slots || !zoneOk || !catchUpOk, onClick: () => void finish(STEP, { schedule: { slot_times: slots, tz: zone.trim(), catch_up_window_h: Number(catchUp) } }) }}
    >
      <div role="group" aria-label="Quick choices" className="flex flex-wrap gap-2">
        {PRESETS.map(([name, value]) => <Button key={name} size="sm" variant="secondary" aria-pressed={times === value} onClick={() => setTimes(value)}>{name}</Button>)}
      </div>
      <Field id="slots" label="Run times" hint={`24-hour times separated by commas, for example 08:00, 18:00. At most ${MAX_SLOTS}.`}>
        <Input id="slots" value={times} aria-invalid={!slots} aria-describedby="slots-hint" onChange={(e) => setTimes(e.target.value)} />
      </Field>
      {!slots ? <p role="alert" className="text-danger">Use different times like 08:00, at most {MAX_SLOTS} of them.</p> : null}
      <Field id="zone" label="Time zone" hint="For example Asia/Dubai.">
        <Input id="zone" value={zone} aria-invalid={!zoneOk} aria-describedby="zone-hint" onChange={(e) => setZone(e.target.value)} />
      </Field>
      {!zoneOk ? <p role="alert" className="text-danger">This time zone is not known. Use a name like Asia/Dubai.</p> : null}
      <Field id="catch-up" label="Catch up after sleep (hours)" hint={`If the computer was off at a run time, the app still runs when it wakes within this many hours. 0 to ${MAX_CATCH_UP_H}.`}>
        <Input id="catch-up" type="number" min={0} max={MAX_CATCH_UP_H} className="max-w-32" value={catchUp} aria-invalid={!catchUpOk} aria-describedby="catch-up-hint" onChange={(e) => setCatchUp(e.target.value)} />
      </Field>
    </StepFrame>
  );
}
