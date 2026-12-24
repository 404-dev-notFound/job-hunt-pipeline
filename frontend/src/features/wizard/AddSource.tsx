import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { call } from "@/api/client";
import type * as T from "@/api/generated/types";
import { keys, waitForTask } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { taskResult } from "./api";
import { urlProblem } from "./source-groups";
import { asBlock } from "./steps";

const DETECT_WAIT_MS = 120_000;
const NOT_KNOWN = "This careers site is not supported yet. Supported: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Teamtailor, Pinpoint, Workday, Oracle and SuccessFactors pages. You can still paste single postings later.";

interface Found {
  source: T.SourceCustom;
  status: string;
  count: number;
  titles: string[];
}

/** The detect_source task result (backend/jhp/sources/detect.py), or null when no supported site was recognised. */
function readDetection(result: Record<string, unknown>): Found | null {
  if (result.detected !== true || typeof result.provider !== "string" || typeof result.name !== "string") return null;
  const check = asBlock(result.verification);
  return {
    source: { name: result.name, kind: result.kind as T.SourceCustom["kind"], provider: result.provider, entry: asBlock(result.entry), location_policy: "standard" },
    status: typeof check.status === "string" ? check.status : "network",
    count: typeof check.count === "number" ? check.count : 0,
    titles: Array.isArray(check.sample_titles) ? check.sample_titles.filter((t): t is string => typeof t === "string") : [],
  };
}

/** Adds one employer from its careers page: check the address, show what was found, save after the user agrees. */
export function AddSource() {
  const client = useQueryClient();
  const { toast } = useAnnouncer();
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [found, setFound] = useState<Found | null>(null);

  const check = async (event: FormEvent) => {
    event.preventDefault();
    const issue = urlProblem(url);
    setProblem(issue);
    setFound(null);
    if (issue) return;
    setBusy(true);
    try {
      const { task_id } = await call("post_api_sources_add_url", { body: { url: url.trim() } });
      const task = await waitForTask(task_id, undefined, DETECT_WAIT_MS);
      const detection = task.status === "succeeded" ? readDetection(taskResult(task)) : null;
      setFound(detection);
      if (!detection) setProblem(task.status === "succeeded" ? NOT_KNOWN : "This page could not be checked. Try again.");
    } catch (e) {
      setProblem(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };
  const add = async (source: T.SourceCustom) => {
    setBusy(true);
    try {
      await call("post_api_sources_custom", { body: source });
      await client.invalidateQueries({ queryKey: keys.sources });
      toast(`${source.name} added.`, "success");
      setFound(null);
      setUrl("");
    } catch (e) {
      setProblem(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card aria-labelledby="add-source-heading">
      <h3 id="add-source-heading" className="text-base font-medium">Add an employer</h3>
      <form noValidate onSubmit={(e) => void check(e)} className="mt-2 flex flex-col gap-3">
        <Field id="source-url" label="Careers page address" hint="The page that lists an employer's open jobs.">
          <Input id="source-url" type="url" inputMode="url" value={url} aria-invalid={problem !== null} aria-describedby={problem ? "source-url-hint source-url-problem" : "source-url-hint"} onChange={(e) => { setUrl(e.target.value); setProblem(null); }} />
        </Field>
        {problem ? <p id="source-url-problem" role="alert" className="text-danger">{problem}</p> : null}
        <div><Button type="submit" variant="secondary" disabled={busy}>{busy ? "Working" : "Check this page"}</Button></div>
      </form>
      {found ? (
        <div role="status" className="mt-4 flex flex-col gap-2 border-t border-border pt-4">
          <p><span className="font-medium break-words">{found.source.name}</span>: {found.count > 0 ? `${found.count} open jobs found.` : found.status === "reachable" || found.status === "empty" ? "the page works, no open jobs right now." : "the site was recognised, but it could not be read just now."}</p>
          {found.titles.length ? <ul className="list-disc pl-5 text-text-secondary">{found.titles.map((title, i) => <li key={`${i}-${title}`} className="break-words">{title}</li>)}</ul> : null}
          <div><Button disabled={busy} onClick={() => void add(found.source)}>Add this employer</Button></div>
        </div>
      ) : null}
    </Card>
  );
}
