import { CircleAlert, CircleCheck, CircleX } from "lucide-react";
import type { Job, JobScore } from "@/api/generated/types";
import type { Evaluation, Gate } from "@/api/proposed";
import { EvidenceLine, ScoreMeter } from "@/components/app/primitives";
import { Badge, Card } from "@/components/ui/misc";
import { needsDescription } from "@/lib/jobs";
import { PasteDescription } from "./PasteDescription";

const DIMENSION_LABEL: Record<string, string> = {
  skills_match: "Skills match",
  experience_level: "Experience level",
  culture_behavioral: "Culture and behaviour",
  career_direction: "Career direction",
  compensation: "Compensation",
};
const GATE_LABEL: Record<string, string> = { eligibility: "Eligibility", language: "Language", location: "Location", work_auth: "Work authorisation", experience: "Experience", education: "Education" };
const GATE_ICON = { PASS: CircleCheck, FLAG: CircleAlert, FAIL: CircleX } as const;
const GATE_TONE = { PASS: "success", FLAG: "warning", FAIL: "danger" } as const;

const MATCH = {
  yes: ["success", "Matched"],
  partial: ["warning", "Partly matched"],
  no: ["danger", "Gap"],
  unknown: ["neutral", "Not in your confirmed facts"],
} as const;

function GateRow({ name, gate }: { name: string; gate: Gate }) {
  const Icon = GATE_ICON[gate.verdict];
  return (
    <li className="flex flex-col gap-0.5">
      <span className="flex items-center gap-2">
        <Badge tone={GATE_TONE[gate.verdict]}><Icon className="size-3" aria-hidden />{gate.verdict === "PASS" ? "Pass" : gate.verdict === "FLAG" ? "Check" : "Fail"}</Badge>
        <span className="font-medium">{GATE_LABEL[name] ?? name}</span>
      </span>
      <span className="text-text-secondary">{gate.note}</span>
      {gate.quote ? <EvidenceLine>Posting says: &ldquo;{gate.quote}&rdquo;</EvidenceLine> : null}
    </li>
  );
}

export function FitPanel({ job, score, evaluation, evaluationMissing }: { job: Job; score: JobScore | undefined; evaluation: Evaluation | null | undefined; evaluationMissing: boolean }) {
  const waiting = needsDescription(job); // an evaluation made without the job text is not shown
  return (
    <Card aria-labelledby="fit-heading" className="border-accent">
      <h2 id="fit-heading" className="text-base font-medium">Fit explanation</h2>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <ScoreMeter score={job.score_5} />
        {score && !waiting ? <Badge tone="accent">{score.verdict}</Badge> : null}
        {score && !waiting ? <span className="text-meta text-text-muted">Confidence {score.confidence}. Estimated by the model, math done in code.</span> : null}
      </div>
      {job.fit_summary ? <p className="mt-2">{job.fit_summary}</p> : null}
      {waiting ? <PasteDescription key={job.job_id} job={job} /> : null}
      {evaluationMissing && !waiting ? <p className="mt-3 text-text-secondary">The detailed evaluation is not available for this job yet.</p> : null}
      {evaluation && !waiting ? (
        <div className="mt-4 flex flex-col gap-5">
          <section aria-labelledby="gates-heading">
            <h3 id="gates-heading" className="mb-2 font-medium">Gates</h3>
            <ul className="flex flex-col gap-3">
              {Object.entries(evaluation.gates).map(([name, gate]) => (gate ? <GateRow key={name} name={name} gate={gate} /> : null))}
            </ul>
          </section>
          <section aria-labelledby="dimensions-heading">
            <h3 id="dimensions-heading" className="mb-2 font-medium">Why this score</h3>
            <ul className="flex flex-col gap-3">
              {evaluation.dimensions.map((d) => (
                <li key={d.id}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{DIMENSION_LABEL[d.id] ?? d.id}</span>
                    <span className="tabular">{d.score_0_100} of 100</span>
                  </div>
                  <p className="text-text-secondary">{d.rationale}</p>
                  {d.evidence.length === 0 ? <EvidenceLine>Evidence level: {d.evidence_level}. No quote available.</EvidenceLine> : null}
                  {d.evidence.map((e, i) => (
                    <EvidenceLine key={i}>From {e.source === "jd" ? "the posting" : "your profile"}: &ldquo;{e.quote}&rdquo;</EvidenceLine>
                  ))}
                </li>
              ))}
            </ul>
          </section>
          <section aria-labelledby="req-heading">
            <h3 id="req-heading" className="mb-2 font-medium">Requirements ({evaluation.requirements.length})</h3>
            <ul className="flex flex-col gap-2">
              {evaluation.requirements.map((r, i) => (
                <li key={i}>
                  <span className="font-medium">{r.requirement}</span>{" "}
                  <Badge tone={MATCH[r.match][0]}>{MATCH[r.match][1]}</Badge>
                  <EvidenceLine>Posting says: &ldquo;{r.jd_quote}&rdquo;</EvidenceLine>
                </li>
              ))}
            </ul>
          </section>
          <section className="grid gap-4 sm:grid-cols-2" aria-label="Strengths and gaps">
            <div>
              <h3 className="mb-1 font-medium">Strengths</h3>
              {evaluation.strengths.length > 0
                ? <ul className="list-disc pl-5">{evaluation.strengths.map((s, i) => <li key={i}>{s.text}</li>)}</ul>
                : <p className="text-text-secondary">None that your confirmed facts support.</p>}
            </div>
            <div>
              <h3 className="mb-1 font-medium">Gaps</h3>
              <ul className="list-disc pl-5">{evaluation.gaps.map((g, i) => <li key={i}>{g.text}</li>)}</ul>
            </div>
          </section>
          {evaluation.risk_flags.length > 0 ? (
            <section aria-labelledby="risk-heading">
              <h3 id="risk-heading" className="mb-1 font-medium">Risks</h3>
              <ul className="flex flex-wrap gap-2">
                {evaluation.risk_flags.map((r, i) => <li key={i}><Badge tone={r.severity === "hard" ? "danger" : "warning"}>{r.code.replace(/_/g, " ")}</Badge></li>)}
              </ul>
            </section>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}
