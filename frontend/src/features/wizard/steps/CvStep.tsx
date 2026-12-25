import { useQueryClient } from "@tanstack/react-query";
import { Upload } from "lucide-react";
import { useRef, useState } from "react";
import { call } from "@/api/client";
import { keys, useBaseCv, useFacts, useSettings, waitForTask } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Textarea } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { friendlyError } from "@/lib/friendly-error";
import { pacificMidnight } from "@/lib/pacific-midnight";
import { useWizard } from "../controller";
import { FactReview } from "../FactReview";
import { NoTemplateNotice, needsTemplateName } from "../NoTemplateNotice";
import { StepFrame } from "../StepFrame";

const STEP = 3;
const PARSE_WAIT_MS = 300_000;
const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const EXTENSIONS = [".pdf", ".docx", ".tex"];

/** Task error codes of parse_cv (backend/jhp/cv/parse.py) and of the AI call behind it. */
const PARSE_ERRORS: Record<string, string> = {
  empty_cv: "No text was found in this file. If it is a scan, export it from your word processor instead.",
  too_long: "This CV is too long to read. Upload a shorter version.",
  extract_failed: "The text of this file could not be read. Try saving it again, or use another format.",
  bad_input: "This file could not be read. Use a PDF, Word (.docx) or LaTeX (.tex) file.",
  forbidden_content: "This LaTeX file uses commands the app does not allow. Upload a PDF or Word file instead.",
  bad_output: "The AI provider answered, but the app could not use the answer. Your CV is saved. Try once more; if it fails again, please report it.",
  provider_rejected: "The AI provider refused the request this app made. That is a bug in the app: your key and your CV are fine. Please update the app or report it.",
  timeout: "The AI took too long to read your CV, so the app stopped waiting. Your CV is saved. Try again in a few minutes.",
  overloaded: "The AI provider is overloaded or has an outage right now. Your key and your CV are fine. Try again in a few minutes.",
  network: "The app could not reach the AI provider. Check your internet connection and try again.",
  interrupted: "The app restarted while it was reading your CV. Upload it again.",
  budget_stopped: "Your spend limit was reached. Raise it in the AI provider step, then upload again.",
  invalid_key: "The AI provider rejected your key. Test it again in the AI provider step.",
  no_credit: "Your AI account has no credit left.",
  rate_limited: "You reached the request limit of your AI account. Wait a few minutes and try again.",
};
const OLLAMA_CANNOT_PARSE = "The Ollama option cannot read CVs. Choose Anthropic or Gemini in the AI provider step, then upload again.";
const PARSE_FAILED = "Your CV was saved, but it could not be read. Try again, or use another format.";

/** Ollama reports a prompt it does not support as bad_output, so only the provider tells the two cases apart. */
function parseError(code: string | null | undefined, provider: string | undefined): string {
  if (code === "quota_exhausted") return `Gemini's daily limit for this key is used up. It starts again at midnight Pacific time (about ${pacificMidnight()} your time). Your CV is saved.`;
  if (code === "bad_output" && provider === "ollama") return OLLAMA_CANNOT_PARSE;
  return PARSE_ERRORS[code ?? ""] ?? PARSE_FAILED;
}

type Reading = { kind: "idle" } | { kind: "busy"; note: string } | { kind: "failed"; note: string } | { kind: "empty" };

export function CvStep() {
  const { finish, setError, saving } = useWizard();
  const client = useQueryClient();
  const base = useBaseCv();
  const facts = useFacts();
  const settings = useSettings();
  const input = useRef<HTMLInputElement>(null);
  const [latex, setLatex] = useState("");
  const [reading, setReading] = useState<Reading>({ kind: "idle" });
  const [closing, setClosing] = useState(false);
  const cards = facts.data ?? [];
  const confirmed = cards.filter((f) => f.status === "confirmed").length;
  const busy = reading.kind === "busy";

  const send = async (file: File) => {
    const name = file.name.toLowerCase();
    if (!EXTENSIONS.some((ext) => name.endsWith(ext))) return setReading({ kind: "failed", note: "Use a PDF, Word (.docx) or LaTeX (.tex) file." });
    if (file.size > MAX_UPLOAD_BYTES) return setReading({ kind: "failed", note: "The file is larger than 5 MB." });
    setReading({ kind: "busy", note: "Reading your CV. This can take a few minutes: if the AI is busy, the app waits and tries again by itself." });
    try {
      const body = new FormData();
      body.append("file", file);
      const { task_id } = await call("post_api_cv_upload", { body });
      const task = await waitForTask(task_id, undefined, PARSE_WAIT_MS);
      await Promise.all([client.refetchQueries({ queryKey: keys.facts }), client.refetchQueries({ queryKey: keys.baseCv })]);
      if (task.status === "failed") return setReading({ kind: "failed", note: parseError(task.error_code, settings.data?.ai?.provider) });
      setLatex("");
      setReading(client.getQueryData<unknown[]>(keys.facts)?.length ? { kind: "idle" } : { kind: "empty" });
    } catch (e) {
      void client.invalidateQueries({ queryKey: keys.baseCv });
      setReading({ kind: "failed", note: friendlyError(e) });
    }
  };

  const done = async () => {
    setError(null);
    setClosing(true);
    try {
      // The API builds the editable CV template for PDF and Word users only in confirm-all. Call it only when nothing is
      // left to check, so it never confirms a fact the user has not looked at.
      const fresh = await call("get_api_facts");
      if (!fresh.some((f) => f.status === "unverified")) await call("post_api_facts_confirm_all");
      void client.invalidateQueries({ queryKey: keys.baseCv });
      await finish(STEP, { cv: { choice: "uploaded" } });
    } catch (e) {
      setError(friendlyError(e));
    } finally {
      setClosing(false);
    }
  };
  const hint = !base.data ? "Add your CV, or skip and do it later." : confirmed === 0 ? "Confirm at least one fact to continue." : cards.some((f) => f.status === "unverified") ? "Check every fact before your first run: a CV from a PDF or Word file is only ready after the last one." : null;

  return (
    <StepFrame
      number={STEP}
      intro="Add your CV. The AI reads it and lists the facts it found, and you check each one."
      skip={base.data ? undefined : { label: "Skip for now", onClick: () => void finish(STEP, { cv: { choice: "skipped" } }) }}
      primary={{ label: "Continue", disabled: !base.data || confirmed === 0 || busy || closing, onClick: () => void done() }}
      hint={hint}
    >
      <Card aria-labelledby="add-cv-heading">
        <h3 id="add-cv-heading" className="text-base font-medium">{base.data ? "Your CV file" : "Add your CV"}</h3>
        {base.data ? <p className="mt-1 break-all text-text-secondary">Saved: {base.data.file_name}. Adding another one replaces it.</p> : null}
        <Tabs defaultValue="file" className="mt-3">
          <TabsList aria-label="How to add your CV">
            <TabsTrigger value="file">Upload a file</TabsTrigger>
            <TabsTrigger value="latex">Paste LaTeX</TabsTrigger>
          </TabsList>
          <TabsContent value="file">
            <input
              ref={input}
              type="file"
              accept={EXTENSIONS.join(",")}
              className="sr-only"
              tabIndex={-1}
              aria-label="CV file"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) void send(file);
              }}
            />
            <Button variant="secondary" disabled={busy || saving} onClick={() => input.current?.click()}><Upload aria-hidden />Choose a PDF, Word or LaTeX file</Button>
            <p className="mt-2 text-meta text-text-muted">Up to 5 MB. The file stays on this computer; its text goes to the AI provider you chose.</p>
            <p className="mt-2 text-text-secondary">From a PDF or Word file, the app builds a clean one-column CV out of the facts you confirm; it does not copy your design. For the best-looking tailored CVs, upload your own LaTeX (.tex) CV: the app keeps its layout and edits only the wording. You get a PDF either way.</p>
          </TabsContent>
          <TabsContent value="latex" className="flex flex-col gap-3">
            <Field id="cv-latex" label="LaTeX source of your CV" hint="Only LaTeX can be pasted. For plain text, save it as a Word file and upload that.">
              <Textarea id="cv-latex" rows={8} spellCheck={false} value={latex} aria-describedby="cv-latex-hint" className="font-mono text-dense" onChange={(e) => setLatex(e.target.value)} />
            </Field>
            <div><Button variant="secondary" disabled={!latex.trim() || busy || saving} onClick={() => void send(new File([latex], "cv.tex", { type: "application/x-tex" }))}>Use this LaTeX</Button></div>
          </TabsContent>
        </Tabs>
        <div role="status" className="mt-3">
          {busy ? <p>{reading.note}</p> : null}
          {reading.kind === "empty" ? <p>No new facts were found in this CV.</p> : null}
        </div>
        {reading.kind === "failed" ? <p role="alert" className="mt-3 text-danger">{reading.note}</p> : null}
        {base.data && !busy && !cards.length ? (
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <p className="text-text-secondary">No facts yet. If your CV is still being read, look again in a minute.</p>
            <Button size="sm" variant="secondary" onClick={() => void facts.refetch()}>Look again</Button>
          </div>
        ) : null}
      </Card>
      {facts.isError ? <p role="alert" className="text-danger">{friendlyError(facts.error)}</p> : null}
      {cards.length ? <FactReview facts={cards} /> : null}
      {needsTemplateName(base.data, cards) ? <NoTemplateNotice facts={cards} /> : null}
    </StepFrame>
  );
}
