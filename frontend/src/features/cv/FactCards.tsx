import { useState } from "react";
import type { FactCard } from "@/api/generated/types";
import { useConfirmAllFacts, useFacts, usePatchFact } from "@/api/hooks";
import { EvidenceLine } from "@/components/app/primitives";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/input";
import { Badge, Card } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { charCount, factTextProblem, hasDirectionControls, MAX_FACT_CHARS, stripDirectionControls, textToValue, valueToText } from "./fact-values";

const STATUS_TONE = { confirmed: "success", unverified: "warning", rejected: "danger" } as const;
const STATUS_LABEL = { confirmed: "Confirmed", unverified: "Needs your review", rejected: "Rejected" } as const;

export const factLabel = (fact: FactCard): string =>
  Object.values(fact.data).filter((v) => typeof v === "string" || typeof v === "number").join(", ") || `Fact ${fact.id ?? ""}`;

export function EditDialog({ fact, onClose }: { fact: FactCard; onClose: () => void }) {
  const patch = usePatchFact();
  const { toast } = useAnnouncer();
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(Object.entries(fact.data).map(([k, v]) => [k, valueToText(v)])));
  const [cleaned, setCleaned] = useState(false);
  const problems = Object.fromEntries(Object.entries(fact.data).map(([k, v]) => [k, factTextProblem(values[k] ?? "", v)]));
  const invalid = Object.values(problems).some(Boolean);
  const change = (key: string, typed: string) => {
    // Direction overrides can make a fact read differently from what is stored, so they are never kept.
    if (hasDirectionControls(typed)) setCleaned(true);
    setValues({ ...values, [key]: stripDirectionControls(typed) });
  };
  const save = () => {
    const data = Object.fromEntries(Object.entries(fact.data).map(([k, v]) => [k, textToValue(values[k] ?? "", v)]));
    patch.mutate({ id: fact.id ?? 0, patch: { data, status: "unverified" } }, {
      onSuccess: () => { toast("Fact saved. Confirm it again to use it.", "success"); onClose(); },
      onError: (e) => toast(friendlyError(e), "error"),
    });
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogTitle className="text-lg font-medium">Edit fact</DialogTitle>
        <DialogDescription className="text-text-secondary">Changing a fact sets it back to needs review.</DialogDescription>
        {Object.entries(fact.data).map(([key, original]) => {
          const text = values[key] ?? "";
          const list = Array.isArray(original);
          return (
            <Field key={key} id={`fact-${key}`} label={key} hint={list ? "Separate the items with commas." : `${charCount(text).toLocaleString("en-US")} of ${MAX_FACT_CHARS.toLocaleString("en-US")} characters`}>
              <Input id={`fact-${key}`} value={text} aria-invalid={problems[key] ? true : undefined} aria-describedby={`fact-${key}-hint${problems[key] ? ` fact-${key}-problem` : ""}`} onChange={(e) => change(key, e.target.value)} />
              {problems[key] ? <p id={`fact-${key}-problem`} role="alert" className="text-danger">{problems[key]}</p> : null}
            </Field>
          );
        })}
        {cleaned ? <p role="status" className="text-text-secondary">Hidden text-direction characters were removed from what you typed.</p> : null}
        <Button onClick={save} disabled={patch.isPending || invalid}>Save fact</Button>
      </DialogContent>
    </Dialog>
  );
}

export function FactCards() {
  const facts = useFacts();
  const patch = usePatchFact();
  const confirmAll = useConfirmAllFacts();
  const { toast } = useAnnouncer();
  const [editing, setEditing] = useState<FactCard | null>(null);
  const pending = (facts.data ?? []).filter((f) => f.status === "unverified").length;
  const setStatus = (fact: FactCard, status: "confirmed" | "rejected") =>
    patch.mutate({ id: fact.id ?? 0, patch: { status } }, { onSuccess: () => toast(`${factLabel(fact)}: ${STATUS_LABEL[status].toLowerCase()}.`, "success"), onError: (e) => toast(friendlyError(e), "error") });

  return (
    <Card aria-labelledby="facts-heading">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="facts-heading" className="text-base font-medium">Facts from your CV</h2>
        <Button variant="secondary" size="sm" disabled={pending === 0 || confirmAll.isPending} onClick={() => confirmAll.mutate(undefined, { onSuccess: (r) => toast(`Confirmed ${r.confirmed} facts.`, "success") })}>
          Confirm all ({pending})
        </Button>
      </div>
      <p className="mt-1 text-text-secondary">Only confirmed facts are used to write documents.</p>
      <ul className="mt-3 flex flex-col divide-y divide-border">
        {(facts.data ?? []).map((fact) => (
          <li key={fact.id} className="flex flex-col gap-1 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{factLabel(fact)}</span>
              <Badge>{fact.kind}</Badge>
              <Badge tone={STATUS_TONE[fact.status ?? "unverified"]}>{STATUS_LABEL[fact.status ?? "unverified"]}</Badge>
            </div>
            {fact.source_quote ? <EvidenceLine>From your CV: &ldquo;{fact.source_quote}&rdquo;</EvidenceLine> : <EvidenceLine>Typed by you, no CV quote.</EvidenceLine>}
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" disabled={fact.status === "confirmed"} onClick={() => setStatus(fact, "confirmed")} aria-label={`Confirm ${factLabel(fact)}`}>Confirm</Button>
              <Button size="sm" variant="ghost" onClick={() => setEditing(fact)} aria-label={`Edit ${factLabel(fact)}`}>Edit</Button>
              <Button size="sm" variant="ghost" disabled={fact.status === "rejected"} onClick={() => setStatus(fact, "rejected")} aria-label={`Reject ${factLabel(fact)}`}>Reject</Button>
            </div>
          </li>
        ))}
      </ul>
      {editing ? <EditDialog fact={editing} onClose={() => setEditing(null)} /> : null}
    </Card>
  );
}
