import { useState, type FormEvent } from "react";
import { call } from "@/api/client";
import { waitForTask } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Textarea } from "@/components/ui/input";
import { friendlyError } from "@/lib/friendly-error";

export function ImportPosting() {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const input = value.trim();
    if (!input) return;
    setBusy(true);
    setError("");
    setStatus("");
    try {
      const body = /^https:\/\/\S+$/i.test(input) ? { url: input } : { text: input };
      const accepted = await call("post_api_paste", { body });
      if (accepted.task_id) {
        const result = await waitForTask(accepted.task_id);
        if (result.status !== "succeeded") {
          setError("The scanner could not load this posting. Copy and paste its text here instead.");
          return;
        }
      }
      setValue("");
      setStatus("Posting queued. The next run will check it against your job preferences.");
    } catch (err) {
      setError(friendlyError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <details id="import-posting" className="mb-4 rounded-card border border-border bg-surface p-3">
      <summary className="cursor-pointer font-medium">Import posting</summary>
      <form onSubmit={(event) => void submit(event)} className="mt-3 flex flex-col gap-3">
        <Field id="import-posting-text" label="Job URL or posting text"
          hint="For text, put the job title first and include the employer, location and posting URL if you have them.">
          <Textarea id="import-posting-text" rows={4} value={value} onChange={(event) => setValue(event.target.value)}
            maxLength={60_000} required disabled={busy} />
        </Field>
        <Button className="self-start" variant="secondary" type="submit" disabled={busy || !value.trim()}>
          {busy ? "Importing" : "Queue posting"}
        </Button>
        {status ? <p role="status">{status}</p> : null}
        {error ? <p role="alert" className="text-danger">{error}</p> : null}
      </form>
    </details>
  );
}
