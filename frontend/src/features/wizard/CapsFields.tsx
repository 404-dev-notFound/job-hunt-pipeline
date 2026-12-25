import { useState } from "react";
import type { Caps } from "@/api/generated/types";
import { Field, Input } from "@/components/ui/input";
import { formatUsd } from "@/lib/jobs";

/** Defaults of the contract (Caps in backend/contracts/models.py), used only until the live settings are loaded. */
export const DEFAULT_CAPS: Required<Caps> = { usd_per_run: 1, usd_per_day: 3, usd_per_month: 25, tokens_per_run: 150_000, tokens_per_day: 400_000 };
export const CAP_FIELDS = [["usd_per_day", "Per day (USD)"], ["usd_per_month", "Per month (USD)"], ["usd_per_run", "Per run (USD)"]] as const;
export type CapDraft = Record<(typeof CAP_FIELDS)[number][0], string>;

export const capDraft = (caps: Caps): CapDraft => ({
  usd_per_day: String(caps.usd_per_day ?? DEFAULT_CAPS.usd_per_day),
  usd_per_month: String(caps.usd_per_month ?? DEFAULT_CAPS.usd_per_month),
  usd_per_run: String(caps.usd_per_run ?? DEFAULT_CAPS.usd_per_run),
});
const isAmount = (text: string): boolean => text.trim() !== "" && Number.isFinite(Number(text)) && Number(text) >= 0;

/** The typed limits merged into the saved ones, or null while a field is not a valid amount. */
export function parseCaps(draft: CapDraft, saved: Caps): Caps | null {
  if (!CAP_FIELDS.every(([key]) => isAmount(draft[key]))) return null;
  return { ...saved, ...Object.fromEntries(CAP_FIELDS.map(([key]) => [key, Number(draft[key])])) };
}

/** Only the limits the user changed on this screen, as numbers: the rest stays as it is live. */
export function editedCaps(draft: CapDraft, initial: CapDraft): Caps {
  return Object.fromEntries(CAP_FIELDS.filter(([key]) => draft[key] !== initial[key]).map(([key]) => [key, Number(draft[key])]));
}

/**
 * The typed limits, and which of them were changed since the last save. The baseline moves to what was sent after every
 * successful save, so a limit set to 10 and back to its first value is a change again and is sent.
 */
export function useCapsDraft(saved: Caps) {
  const [baseline, setBaseline] = useState(() => capDraft(saved));
  const [draft, setDraft] = useState(baseline);
  return {
    draft,
    setDraft,
    /** Limits changed on this screen, as numbers: the rest stays as it is live. */
    edited: (): Caps => editedCaps(draft, baseline),
    /** Call after a save that sent `sent` (the draft as it was when saving started). */
    markSaved: (sent: CapDraft): void => setBaseline(sent),
  };
}

export const capsText = (caps: Caps): string =>
  `${formatUsd(caps.usd_per_day ?? DEFAULT_CAPS.usd_per_day)} per day, ${formatUsd(caps.usd_per_month ?? DEFAULT_CAPS.usd_per_month)} per month, ${formatUsd(caps.usd_per_run ?? DEFAULT_CAPS.usd_per_run)} per run`;

export function CapsFields({ draft, onChange }: { draft: CapDraft; onChange: (draft: CapDraft) => void }) {
  return (
    <fieldset>
      <legend className="text-sm font-medium">Spend limits</legend>
      <p id="caps-note" className="mb-3 text-text-secondary">AI work stops when a limit is reached. Amounts are estimates; your provider's own billing page is the source of truth. 0 stops all paid AI work.</p>
      <div className="grid gap-4 sm:grid-cols-3">
        {CAP_FIELDS.map(([key, label]) => (
          <Field key={key} id={key} label={label}>
            <Input id={key} type="number" inputMode="decimal" min={0} step={0.5} value={draft[key]} aria-invalid={!isAmount(draft[key])} aria-describedby="caps-note" onChange={(e) => onChange({ ...draft, [key]: e.target.value })} />
          </Field>
        ))}
      </div>
    </fieldset>
  );
}
