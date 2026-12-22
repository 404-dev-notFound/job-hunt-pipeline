import { useState } from "react";
import { useSaveSchedule, useSchedule } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { useAnnouncer } from "@/lib/announcer";
import { formatDateTime } from "@/lib/jobs";
import { Label } from "@/components/ui/input";

const SLOT = /^([01]\d|2[0-3]):[0-5]\d$/;
const PRESETS: Array<[string, string[]]> = [["Every 4 hours", ["06:00", "10:00", "14:00", "18:00", "22:00"]], ["Twice a day", ["08:00", "18:00"]], ["Weekday mornings", ["08:00"]]];

export function ScheduleSettings() {
  const schedule = useSchedule();
  const save = useSaveSchedule();
  const { toast } = useAnnouncer();
  const [draft, setDraft] = useState<{ slots: string; tz: string } | null>(null);
  const data = schedule.data;
  if (!data) return <p role="status" className="text-text-muted">Loading schedule</p>;
  const slots = draft?.slots ?? data.slot_times.join(", ");
  const tz = draft?.tz ?? data.tz ?? "UTC";
  const parsed = slots.split(",").map((s) => s.trim()).filter(Boolean);
  const valid = parsed.length > 0 && parsed.length <= 8 && parsed.every((s) => SLOT.test(s));

  const apply = (body: { slot_times?: string[]; tz?: string; enabled?: boolean }) =>
    save.mutate(
      { slot_times: data.slot_times, tz: data.tz ?? "UTC", enabled: data.enabled ?? false, catch_up_window_h: data.catch_up_window_h ?? 12, paused_until: data.paused_until ?? null, ...body },
      { onSuccess: () => { toast("Schedule saved.", "success"); setDraft(null); }, onError: (e) => toast(e.message, "error") },
    );

  return (
    <Card aria-labelledby="schedule-heading">
      <h2 id="schedule-heading" className="text-base font-medium">Scan schedule</h2>
      <p className="mt-1 text-text-secondary">Last run {formatDateTime(data.last_run_at) || "never"}. Next run {data.enabled ? formatDateTime(data.next_run_at) || "not planned" : "none, the schedule is off"}.</p>
      <div className="mt-4 flex items-center gap-3">
        <Switch id="schedule-enabled" checked={data.enabled ?? false} onCheckedChange={(enabled) => apply({ enabled })} />
        <Label htmlFor="schedule-enabled">Run on a schedule</Label>
      </div>
      <div className="mt-4 flex flex-wrap gap-2" role="group" aria-label="Presets">
        {PRESETS.map(([name, times]) => <Button key={name} size="sm" variant="secondary" onClick={() => setDraft({ slots: times.join(", "), tz })}>{name}</Button>)}
      </div>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <Field id="slots" label="Run times (24-hour, comma separated)" hint="For example 09:30, 13:30"><Input id="slots" value={slots} aria-invalid={!valid} onChange={(e) => setDraft({ slots: e.target.value, tz })} /></Field>
        <Field id="tz" label="Time zone" hint="For example Asia/Dubai or UTC"><Input id="tz" value={tz} onChange={(e) => setDraft({ slots, tz: e.target.value })} /></Field>
      </div>
      {!valid ? <p role="alert" className="mt-2 text-danger">Use times like 09:30, at most 8 of them.</p> : null}
      <Button className="mt-4" disabled={!valid || save.isPending || !draft} onClick={() => apply({ slot_times: parsed, tz })}>Save schedule</Button>
    </Card>
  );
}
