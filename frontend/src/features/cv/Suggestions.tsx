import { useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import type { CvChange, FactCard, GuardCheck } from "@/api/generated/types";
import { useCvDiff, useFacts, useGuardReport, usePatchFact } from "@/api/hooks";
import { EvidenceLine } from "@/components/app/primitives";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/switch";
import { Label } from "@/components/ui/input";
import { Badge, Card } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { factLabel } from "./FactCards";

export type GuardState =
  | { kind: "blocked"; message: string }
  | { kind: "supported"; factIds: number[] }
  | { kind: "needs-fact"; facts: FactCard[] }
  | { kind: "removed" }
  | { kind: "new-claim" };

/** Why this job got the base CV, from the machine codes of the guard report (backend/jhp/cv/builder.py and base_cv.py). */
export function baseCvReason(checks: readonly GuardCheck[]): string {
  const has = (...codes: string[]) => checks.some((c) => codes.includes(c.code));
  if (has("generated_cv_used", "base_compile_failed")) return "Your LaTeX file did not compile here, so the CV was not tailored.";
  if (has("no_base_cv")) return "There is no base CV to tailor yet.";
  if (has("not_tailored")) return "This CV was rebuilt without the AI, so it is your base CV.";
  if (has("slots_unsupported")) return "Your base CV was used: this file has no bullets the app can edit.";
  if (has("no_confirmed_facts")) return "Your base CV was used: there are no confirmed facts to tailor with.";
  if (has("llm_failed", "bad_output")) return "Your base CV was used: the AI did not give a usable answer.";
  if (has("no_changes")) return "Your base CV was used: the AI proposed no changes for this job.";
  const blocked = new Set(checks.filter((c) => c.severity === "block" && c.slot_id).map((c) => c.slot_id)).size;
  if (has("too_many_fallbacks") && blocked > 0) return `Your base CV was used: the fact check blocked ${blocked} of the AI's edits.`;
  return "Your base CV was used: the tailored version did not pass the final checks.";
}

/** Derives the fact-guard chip of one suggestion from the guard report and the confirmed facts. */
export function guardStateOf(change: CvChange, checks: GuardCheck[], facts: FactCard[]): GuardState {
  const block = checks.find((c) => c.severity === "block" && c.slot_id === change.slot_id);
  if (block) return { kind: "blocked", message: block.message };
  if (change.after == null) return { kind: "removed" };
  const ids = change.fact_ids ?? [];
  if (ids.length === 0) return { kind: "new-claim" };
  const unconfirmed = ids.map((id) => facts.find((f) => f.id === id)).filter((f): f is FactCard => !f || f.status !== "confirmed");
  return unconfirmed.length > 0 ? { kind: "needs-fact", facts: unconfirmed } : { kind: "supported", factIds: ids };
}

function Chip({ state }: { state: GuardState }) {
  if (state.kind === "blocked") return <Badge tone="danger">Blocked: {state.message}</Badge>;
  if (state.kind === "supported") return <Badge tone="success">Supported by your confirmed facts ({state.factIds.map((i) => `#${i}`).join(", ")})</Badge>;
  if (state.kind === "needs-fact") return <Badge tone="warning">New claim, confirm the fact behind it</Badge>;
  if (state.kind === "removed") return <Badge tone="neutral">Left out for this job</Badge>;
  return <Badge tone="warning">New claim, needs your confirmation</Badge>;
}

function Hunk({ change, state, decision, onDecide }: { change: CvChange; state: GuardState; decision: "accepted" | "dismissed" | undefined; onDecide: (d: "accepted" | "dismissed") => void }) {
  const patch = usePatchFact();
  const { toast } = useAnnouncer();
  const [confirmedClaim, setConfirmedClaim] = useState(false);
  const canAccept = state.kind === "supported" || state.kind === "removed" || (state.kind === "new-claim" && confirmedClaim);
  return (
    <li className="flex flex-col gap-2 py-4" data-slot={change.slot_id}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium capitalize">{change.kind}</span>
        <span className="text-meta text-text-muted">{change.slot_id}</span>
        <Chip state={state} />
        {decision ? <Badge tone={decision === "accepted" ? "success" : "neutral"}>{decision === "accepted" ? "Accepted" : "Dismissed"}</Badge> : null}
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <div className="rounded-control bg-surface-2 p-2"><p className="text-meta font-medium text-text-secondary">Before</p><p className="line-through decoration-text-muted">{change.before ?? "(empty)"}</p></div>
        <div className="rounded-control bg-accent-subtle p-2"><p className="text-meta font-medium text-accent-text">After</p><p>{change.after ?? "(removed)"}</p></div>
      </div>
      {state.kind === "removed" ? null : <EvidenceLine>{(change.fact_ids ?? []).length ? `Based on fact ${(change.fact_ids ?? []).map((i) => `#${i}`).join(", ")}.` : "No fact backs this wording yet."}</EvidenceLine>}
      {state.kind === "needs-fact" ? (
        <div className="flex flex-wrap gap-2">
          {state.facts.map((f) => (
            <Button key={f.id ?? 0} size="sm" variant="secondary" onClick={() => patch.mutate({ id: f.id ?? 0, patch: { status: "confirmed" } }, { onSuccess: () => toast(`Confirmed ${factLabel(f)}.`, "success") })}>
              Confirm fact: {factLabel(f)}
            </Button>
          ))}
        </div>
      ) : null}
      {state.kind === "new-claim" ? (
        <div className="flex items-center gap-2">
          <Checkbox id={`claim-${change.slot_id}`} checked={confirmedClaim} onCheckedChange={(v) => setConfirmedClaim(v === true)} />
          <Label htmlFor={`claim-${change.slot_id}`}>This claim is true and I can back it up</Label>
        </div>
      ) : null}
      <div className="flex gap-2">
        <Button size="sm" disabled={!canAccept || decision === "accepted"} onClick={() => onDecide("accepted")} aria-label={`Accept ${change.slot_id}`}>Accept</Button>
        <Button size="sm" variant="ghost" disabled={decision === "dismissed"} onClick={() => onDecide("dismissed")} aria-label={`Dismiss ${change.slot_id}`}>Dismiss</Button>
      </div>
    </li>
  );
}

type Decisions = Record<string, "accepted" | "dismissed">;
const DECISIONS_KEY = "jhp.cv-decisions";

/** Accept/dismiss choices are review marks kept in this browser only (no API stores them yet); no secrets involved. */
function useDecisions(jobId: string | undefined): [Decisions, (next: Decisions) => void] {
  const read = (): Decisions => {
    try {
      const all = JSON.parse(window.localStorage.getItem(DECISIONS_KEY) ?? "{}") as Record<string, Decisions>;
      return (jobId && all[jobId]) || {};
    } catch {
      return {};
    }
  };
  const [decisions, setState] = useState<Decisions>(read);
  useEffect(() => setState(read()), [jobId]);
  const set = (next: Decisions) => {
    setState(next);
    if (!jobId) return;
    try {
      const all = JSON.parse(window.localStorage.getItem(DECISIONS_KEY) ?? "{}") as Record<string, Decisions>;
      window.localStorage.setItem(DECISIONS_KEY, JSON.stringify({ ...all, [jobId]: next }));
    } catch {
      /* storage unavailable: the choice still applies for this visit */
    }
  };
  return [decisions, set];
}

export function Suggestions({ jobId }: { jobId: string | undefined }) {
  const diff = useCvDiff(jobId);
  const guard = useGuardReport(jobId ?? "");
  const facts = useFacts();
  const [decisions, setDecisions] = useDecisions(jobId);
  if (!jobId) return <Card><p className="text-text-secondary">Choose a job to see the suggested CV changes.</p></Card>;
  const changes = diff.data?.changes ?? [];
  const checks = guard.data?.checks ?? [];
  return (
    <Card aria-labelledby="suggest-heading">
      <h2 id="suggest-heading" className="text-base font-medium">AI suggestions for {jobId}</h2>
      <p className="mt-1 text-text-secondary">Each change is checked against your confirmed facts. Accepting records your review in this browser; nothing is sent anywhere.</p>
      {diff.data?.base_used && !guard.isLoading ? <p role="note" className="mt-2 text-warning">{baseCvReason(checks)}</p> : null}
      {diff.isLoading ? <p role="status" className="mt-2 text-text-muted">Loading suggestions</p> : null}
      {diff.error instanceof ApiError && diff.error.status === 404 ? <p className="mt-2">No CV has been prepared for this job yet.</p> : null}
      {diff.data && !diff.data.base_used && changes.length === 0 ? <p className="mt-2">Only the order changed: the bullets that matter most for this job come first.</p> : null}
      <ul className="mt-2 divide-y divide-border">
        {changes.map((change) => (
          <Hunk key={`${change.slot_id}:${change.before === null}`} change={change} state={guardStateOf(change, checks, facts.data ?? [])} decision={decisions[change.slot_id]} onDecide={(d) => setDecisions({ ...decisions, [change.slot_id]: d })} />
        ))}
      </ul>
    </Card>
  );
}
