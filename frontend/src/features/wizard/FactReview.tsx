import { Check, Pencil, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import type { FactCard } from "@/api/generated/types";
import { usePatchFact } from "@/api/hooks";
import { EvidenceLine } from "@/components/app/primitives";
import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/misc";
import { EditDialog, factLabel } from "@/features/cv/FactCards";
import { fieldLabel, kindLabel, valueToText } from "@/features/cv/fact-values";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";

const evidence = (fact: FactCard): string => {
  if (fact.provenance === "cv_quote" && fact.source_quote) return `From your CV: “${fact.source_quote}”`;
  if (fact.provenance === "user_typed") return "Typed by you.";
  if (fact.provenance === "user_cannot_confirm") return "This text looks unsafe to use as it is. Edit it before you confirm it, or remove it.";
  return "The AI worked this out; the exact words are not in your CV. Check it carefully.";
};

/** Shows the unreviewed facts one at a time. Nothing is used in a document until the user confirms it here. */
export function FactReview({ facts }: { facts: FactCard[] }) {
  const patch = usePatchFact();
  const { announce, toast } = useAnnouncer();
  const [editing, setEditing] = useState<FactCard | null>(null);
  const [later, setLater] = useState<ReadonlySet<number>>(new Set());
  const heading = useRef<HTMLHeadingElement>(null);

  const waiting = facts.filter((f) => f.status === "unverified");
  const reviewed = facts.filter((f) => f.status !== "unverified");
  const confirmed = facts.filter((f) => f.status === "confirmed").length;
  // Facts put off until later come back once the others are done.
  const current = waiting.find((f) => !later.has(f.id ?? 0)) ?? waiting[0];

  const setStatus = (fact: FactCard, status: "confirmed" | "rejected" | "unverified", done: string) =>
    patch.mutate(
      { id: fact.id ?? 0, patch: { status } },
      {
        onSuccess: () => {
          announce(done);
          heading.current?.focus();
        },
        onError: (e) => toast(friendlyError(e), "error"),
      },
    );
  const decideLater = (fact: FactCard) => {
    setLater((ids) => new Set([...ids].filter((id) => waiting.some((f) => f.id === id && f.id !== fact.id)).concat(fact.id ?? 0)));
    heading.current?.focus();
  };

  return (
    <section aria-labelledby="facts-heading" className="flex flex-col gap-4">
      <div>
        <h3 id="facts-heading" ref={heading} tabIndex={-1} className="text-base font-medium">Check the facts, one by one</h3>
        <p className="text-text-secondary">Documents use only the facts you confirm. {confirmed} confirmed, {waiting.length} left to check.</p>
      </div>
      {current ? (
        <Card aria-label="Fact to check" className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2"><Badge>{kindLabel(current.kind)}</Badge></div>
          <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-[8rem_1fr]">
            {Object.entries(current.data).filter(([, value]) => valueToText(value) !== "").map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="text-text-secondary">{fieldLabel(key)}</dt>
                <dd className="font-medium break-words">{valueToText(value)}</dd>
              </div>
            ))}
          </dl>
          <EvidenceLine>{evidence(current)}</EvidenceLine>
          <div className="flex flex-wrap gap-2">
            <Button disabled={patch.isPending || current.provenance === "user_cannot_confirm"} onClick={() => setStatus(current, "confirmed", `Confirmed: ${factLabel(current)}.`)}><Check aria-hidden />This is correct</Button>
            <Button variant="secondary" disabled={patch.isPending} onClick={() => setEditing(current)}><Pencil aria-hidden />Edit</Button>
            <Button variant="secondary" disabled={patch.isPending} onClick={() => setStatus(current, "rejected", `Removed: ${factLabel(current)}.`)}><Trash2 aria-hidden />Remove</Button>
            {waiting.length > 1 ? <Button variant="ghost" disabled={patch.isPending} onClick={() => decideLater(current)}>Decide later</Button> : null}
          </div>
        </Card>
      ) : facts.length ? (
        <p className="text-success">Every fact is checked.</p>
      ) : null}
      {reviewed.length ? (
        <details>
          <summary className="cursor-pointer text-sm font-medium">Facts you have checked ({reviewed.length})</summary>
          <ul className="mt-2 flex flex-col divide-y divide-border">
            {reviewed.map((fact) => (
              <li key={fact.id} className="flex flex-wrap items-center gap-2 py-2">
                <Badge tone={fact.status === "confirmed" ? "success" : "neutral"}>{fact.status === "confirmed" ? "Confirmed" : "Removed"}</Badge>
                <span className="min-w-0 flex-1 break-words">{factLabel(fact)}</span>
                <Button size="sm" variant="ghost" disabled={patch.isPending} aria-label={`Check again: ${factLabel(fact)}`} onClick={() => setStatus(fact, "unverified", `Back on the list: ${factLabel(fact)}.`)}>Check again</Button>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {editing ? <EditDialog fact={editing} onClose={() => setEditing(null)} /> : null}
    </section>
  );
}
