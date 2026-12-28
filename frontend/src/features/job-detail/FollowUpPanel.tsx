import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { call } from "@/api/client";
import type { Contact, FollowUp, FollowUpAction, FollowUpSchedule } from "@/api/generated/types";
import { keys } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { formatDateTime } from "@/lib/jobs";

const OPEN = new Set(["scheduled", "drafting", "draft_ready", "sending", "delivery_unknown"]);
const STATUS: Record<FollowUp["status"], string> = {
  scheduled: "Scheduled", drafting: "Writing draft", draft_ready: "Draft ready",
  sending: "Sending through Gmail", sent: "Sent", replied: "Conversation continued",
  cancelled: "Cancelled", failed: "Follow-up failed", delivery_unknown: "Delivery unconfirmed",
};
const ERRORS: Record<string, string> = {
  gmail_thread_unavailable: "Gmail could not verify the original message and its recipient. Check the Message-ID and reconnect Gmail if needed.",
  gmail_send_unconfirmed: "Check Gmail Sent before deciding what to do next.",
  gmail_send_rejected: "Gmail rejected the reply. Check the connected account and sending permissions.",
  worker_interrupted: "The worker stopped while processing this follow-up.",
  no_facts: "Confirm at least one CV fact before scheduling a draft.",
  budget_stopped: "The AI spend limit was reached.",
  llm_failed: "The AI provider could not write the draft. Check your provider connection.",
  all_rejected: "The AI draft failed the fact check.",
};

export const activityKey = (id: string) => ["job-activity", id] as const;

function profileUrl(contact: Contact | undefined): string | undefined {
  try {
    const url = new URL(contact?.linkedin_url ?? "");
    if (url.protocol === "https:" && ["www.linkedin.com", "linkedin.com"].includes(url.hostname)
        && url.pathname.startsWith("/in/") && !url.username && !url.password) return url.href;
  } catch {
    return undefined;
  }
}

export function FollowUpPanel({ jobId, canSchedule, contacts }: {
  jobId: string;
  canSchedule: boolean;
  contacts: Contact[];
}) {
  const cache = useQueryClient();
  const { toast } = useAnnouncer();
  const path = { id: jobId };
  const queryKey = ["follow-up", jobId] as const;
  const followup = useQuery({
    queryKey,
    queryFn: () => call("get_api_jobs_id_follow_up", { path }),
    refetchInterval: (query) => ["scheduled", "drafting", "sending"].includes(query.state.data?.status ?? "") ? 5000 : false,
  });
  const refresh = (value: FollowUp) => {
    cache.setQueryData(queryKey, value);
    void cache.invalidateQueries({ queryKey: activityKey(jobId) });
    void cache.invalidateQueries({ queryKey: keys.jobs });
    void cache.invalidateQueries({ queryKey: keys.job(jobId) });
  };
  const schedule = useMutation({
    mutationFn: (body: FollowUpSchedule) => call("put_api_jobs_id_follow_up", { path, body }),
    onSuccess: refresh,
  });
  const record = useMutation({
    mutationFn: (action: FollowUpAction["action"]) => call("patch_api_jobs_id_follow_up", { path, body: { action } }),
    onSuccess: refresh,
  });
  const [channel, setChannel] = useState<FollowUpSchedule["channel"]>("linkedin");
  const [contact, setContact] = useState("");
  const [due, setDue] = useState("");
  const [messageId, setMessageId] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const value = followup.data;
  const busy = schedule.isPending || record.isPending;
  const gmail = channel === "gmail";
  const available = gmail ? contacts.filter((entry) => entry.email) : contacts;
  const selected = available.find((entry) => String(entry.id) === contact);
  const url = profileUrl(contacts.find((entry) => entry.id === value?.contact_id));
  const maySchedule = canSchedule && (!value || !OPEN.has(value.status));
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!selected || !confirmed || !due || !Number.isFinite(Date.parse(due))) return;
    schedule.mutate({ contact_id: selected.id, due_at: new Date(due).toISOString(), channel,
      gmail_message_id: gmail ? messageId.trim() : null });
  };

  return (
    <Card aria-labelledby="follow-up-heading">
      <h2 id="follow-up-heading" className="text-base font-medium">Follow-up</h2>
      {value ? (
        <div className="mt-3 flex flex-col gap-2">
          <p>{STATUS[value.status]} Â· {value.channel === "gmail" ? "Gmail" : "LinkedIn"}</p>
          <p className="text-meta text-text-secondary">Due {formatDateTime(value.due_at)}. Updated {formatDateTime(value.updated_at)}.</p>
          {value.error_code ? <p role="status" className="text-text-secondary">{ERRORS[value.error_code] ?? "Check the job status and AI settings before scheduling again."}</p> : null}
          {value.status === "draft_ready" && value.draft_body ? (
            <>
              <p className="whitespace-pre-wrap rounded-card border border-border p-3">{value.draft_body}</p>
              <div className="flex flex-wrap items-center gap-3">
                <Button size="sm" variant="secondary" onClick={() => {
                  if (value.draft_body) void navigator.clipboard.writeText(value.draft_body).then(
                    () => toast("Draft copied.", "success"), () => toast("Select the draft text to copy it.", "error"));
                }}>Copy draft</Button>
                {url ? <a className="text-accent-text underline" href={url} target="_blank" rel="noopener noreferrer">Open LinkedIn profile</a> : null}
              </div>
            </>
          ) : null}
          {value.draft_body && value.status !== "draft_ready" ? (
            <details>
              <summary className="cursor-pointer text-sm font-medium">Follow-up message</summary>
              <p className="mt-2 whitespace-pre-wrap text-text-secondary">{value.draft_body}</p>
            </details>
          ) : null}
          <div className="flex flex-wrap gap-2">
            {["draft_ready", "delivery_unknown"].includes(value.status) && <Button size="sm" variant="secondary" disabled={busy} onClick={() => record.mutate("sent")}>Mark sent</Button>}
            {["scheduled", "drafting", "draft_ready", "sent", "failed", "delivery_unknown"].includes(value.status) && <Button size="sm" variant="secondary" disabled={busy} onClick={() => record.mutate("replied")}>Record a reply</Button>}
            {["scheduled", "drafting", "draft_ready", "failed", "delivery_unknown"].includes(value.status) && <Button size="sm" variant="ghost" disabled={busy} onClick={() => record.mutate("cancelled")}>Cancel follow-up</Button>}
          </div>
        </div>
      ) : null}
      {followup.isError || schedule.isError || record.isError ? <p role="alert" className="mt-2 text-danger">{friendlyError(followup.error ?? schedule.error ?? record.error)}</p> : null}
      {!value && !canSchedule ? <p className="mt-2 text-text-secondary">Record your application to schedule a follow-up.</p> : null}
      {maySchedule ? (
        <form className="mt-3 flex flex-col gap-3" onSubmit={submit}>
          <Field id="follow-up-channel" label="Channel">
            <select id="follow-up-channel" className="rounded-md border border-border bg-surface p-2" value={channel}
              onChange={(e) => { setChannel(e.target.value as FollowUpSchedule["channel"]); setContact(""); setConfirmed(false); }}>
              <option value="linkedin">LinkedIn draft</option>
              <option value="gmail">Gmail automatic reply</option>
            </select>
          </Field>
          <Field id="follow-up-contact" label="Hiring contact">
            <select id="follow-up-contact" className="rounded-md border border-border bg-surface p-2" value={contact} onChange={(e) => setContact(e.target.value)} required>
              <option value="">Choose a contact</option>
              {available.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}{gmail ? ` (${entry.email})` : ""}</option>)}
            </select>
          </Field>
          {!available.length ? <p className="text-text-secondary">{gmail ? "Add a hiring contact with an email address." : "Add a hiring contact below."}</p> : null}
          <Field id="follow-up-time" label="Follow-up date and time">
            <Input id="follow-up-time" type="datetime-local" value={due} onChange={(e) => setDue(e.target.value)} required />
          </Field>
          {gmail ? <>
            <Field id="follow-up-message-id" label="Original Gmail Message-ID">
              <Input id="follow-up-message-id" value={messageId} maxLength={250} onChange={(e) => setMessageId(e.target.value)} required />
            </Field>
            <p className="text-meta text-text-secondary">In Gmail Sent, open the original email and choose Show original. Copy its Message-ID. Turn on follow-up sending in Gmail setup first.</p>
          </> : <p className="text-meta text-text-secondary">If they reply on LinkedIn before this time, record it here. You can copy and send the draft once it is ready.</p>}
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-1" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} required />
            {gmail ? "I already emailed this contact. Send one AI-written reply if the Gmail thread is still waiting." : "I already contacted this person and am waiting for a reply."}
          </label>
          <Button type="submit" variant="secondary" disabled={busy || followup.isPending || !selected || !confirmed || !due || (gmail && !messageId.trim())}>Schedule follow-up</Button>
        </form>
      ) : null}
    </Card>
  );
}
