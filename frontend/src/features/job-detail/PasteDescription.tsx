import { useState, type FormEvent } from "react";
import { call } from "@/api/client";
import type { Job } from "@/api/generated/types";
import { Button } from "@/components/ui/button";
import { Field, Textarea } from "@/components/ui/input";
import { friendlyError } from "@/lib/friendly-error";

const MIN_CHARS = 300;
const MAX_CHARS = 50_000;

/** The pasted text with this job's own title, employer and link on top, so the pipeline files it under this job. */
export function pasteBody(job: Pick<Job, "role" | "company" | "location" | "url">, text: string): string {
  const head = [["Title", job.role], ["Company", job.company], ["Location", job.location]].filter(([, value]) => value).map(([label, value]) => `${label}: ${value}`);
  return [...head, ...(job.url ? [job.url] : []), "", text.trim()].join("\n");
}

/** Shown while a job waits for its description: the user pastes the text and the next run scores it. */
export function PasteDescription({ job }: { job: Job }) {
  const [text, setText] = useState("");
  const [state, setState] = useState<"idle" | "busy" | "saved">("idle");
  const [problem, setProblem] = useState<string | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (text.trim().length < MIN_CHARS) {
      setProblem(`Paste the whole job text (at least ${MIN_CHARS} characters).`);
      return;
    }
    setState("busy");
    setProblem(null);
    try {
      await call("post_api_paste", { body: { text: pasteBody(job, text) } });
      setState("saved");
    } catch (e) {
      setProblem(friendlyError(e));
      setState("idle");
    }
  };
  if (state === "saved") return <p role="status" className="mt-4">Saved. The next run reads this text and scores the job.</p>;
  return (
    <form noValidate onSubmit={(e) => void submit(e)} className="mt-4 flex flex-col gap-3">
      <Field id="job-text" label="Job description" hint="Open the posting, copy the whole text and paste it here.">
        <Textarea id="job-text" rows={8} maxLength={MAX_CHARS} value={text} aria-invalid={problem !== null} aria-describedby={problem ? "job-text-hint job-text-problem" : "job-text-hint"} onChange={(e) => { setText(e.target.value); setProblem(null); }} />
      </Field>
      {problem ? <p id="job-text-problem" role="alert" className="text-danger">{problem}</p> : null}
      <div><Button type="submit" variant="secondary" disabled={state === "busy"}>{state === "busy" ? "Saving" : "Save description"}</Button></div>
    </form>
  );
}
