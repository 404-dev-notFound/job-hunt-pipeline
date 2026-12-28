import { useQuery } from "@tanstack/react-query";
import { call } from "@/api/client";
import { activityKey, FollowUpPanel } from "./FollowUpPanel";
import { ArrowLeft, ExternalLink } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import { useAddContact, useContacts, useEvaluation, useGuardReport, useJob, useJobEvents, useJobScores, useMarkReviewed, usePatchJob } from "@/api/hooks";
import { ErrorNotice, EvidenceLine, PageHeader, StatusPill } from "@/components/app/primitives";
import { Button, buttonVariants } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Card, Skeleton } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { formatDateTime, jobTitle } from "@/lib/jobs";
import { DocumentsPanel } from "./DocumentsPanel";
import { FitPanel } from "./FitPanel";
import { boardForPosting, useJobBoards } from "@/features/sources/BoardAttribution";

/** Only https links are ever rendered as hrefs; scraped URLs are data. */
export const isSafeHttps = (value: string | null | undefined): value is string => {
  if (!value) return false;
  try {
    return new URL(value).protocol === "https:";
  } catch {
    return false;
  }
};

function ContactsCard({ jobId }: { jobId: string }) {
  const contacts = useContacts(jobId);
  const add = useAddContact(jobId);
  const { toast } = useAnnouncer();
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [email, setEmail] = useState("");
  const [linkedin, setLinkedin] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    add.mutate({ name: name.trim(), title: title.trim() || null, email: email.trim() || null, linkedin_url: linkedin.trim() || null }, {
      onSuccess: () => { setName(""); setTitle(""); setEmail(""); setLinkedin(""); toast("Contact added.", "success"); },
      onError: (error) => toast(error.message, "error"),
    });
  };
  return (
    <Card aria-labelledby="contacts-heading">
      <h2 id="contacts-heading" className="text-base font-medium">Contacts</h2>
      <ul className="mt-2 flex flex-col gap-1">
        {(contacts.data ?? []).map((c) => (
          <li key={c.id}>{c.name}{c.title ? `, ${c.title}` : ""}</li>
        ))}
      </ul>
      <form onSubmit={submit} className="mt-3 flex flex-col gap-3">
        <Field id="contact-name" label="Name"><Input id="contact-name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} /></Field>
        <Field id="contact-title" label="Title"><Input id="contact-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} /></Field>
        <Field id="contact-email" label="Email"><Input id="contact-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} /></Field>
        <Field id="contact-linkedin" label="LinkedIn profile URL"><Input id="contact-linkedin" type="url" value={linkedin} onChange={(e) => setLinkedin(e.target.value)} maxLength={2048} /></Field>
        <Button type="submit" variant="secondary" disabled={add.isPending || !name.trim()}>Add contact</Button>
      </form>
    </Card>
  );
}

const activityLabels: Record<string, string> = {
  "job.patch": "Job details updated",
  "contact.added": "Hiring contact added",
  "contact.deleted": "Hiring contact removed",
  "follow_up.scheduled": "Follow-up scheduled",
  "follow_up.drafting": "Drafting started",
  "follow_up.draft_ready": "Follow-up draft ready",
  "follow_up.sending": "Gmail delivery started",
  "follow_up.sent": "Follow-up sent",
  "follow_up.replied": "Conversation continued",
  "follow_up.cancelled": "Follow-up cancelled",
  "follow_up.failed": "Follow-up failed",
  "follow_up.delivery_unknown": "Gmail delivery unconfirmed",
};

export default function JobDetailPage() {
  const { jobId = "" } = useParams();
  const job = useJob(jobId);
  const scores = useJobScores(jobId);
  const evaluation = useEvaluation(jobId);
  const guard = useGuardReport(jobId);
  const events = useJobEvents(jobId);
  const contacts = useContacts(jobId);
  const boards = useJobBoards();
  const activity = useQuery({ queryKey: activityKey(jobId), enabled: Boolean(jobId),
    queryFn: () => call("get_api_jobs_id_activity", { path: { id: jobId } }), refetchInterval: 10000 });
  const reviewed = useMarkReviewed();
  const patch = usePatchJob();
  const { toast } = useAnnouncer();

  if (job.isLoading) return <Skeleton className="h-64 w-full" />;
  if (job.isError || !job.data) return <ErrorNotice error={job.error ?? new Error("Job not found.")} retry={() => void job.refetch()} />;
  const data = job.data;
  const canOpen = Boolean(data.reviewed_at) && isSafeHttps(data.apply_url ?? data.url);
  const target = data.apply_url ?? data.url;
  const board = boardForPosting(boards.data ?? [], data.url);
  const blocked = (guard.data?.checks ?? []).filter((c) => c.severity === "block").length;
  const alreadyApplied = data.status === "Applied" || data.status === "Interview" || data.status === "Offer";

  const timeline = [
    { id: "created", at: data.created_at, label: "Job added" },
    ...(data.reviewed_at ? [{ id: "reviewed", at: data.reviewed_at, label: "Documents reviewed" }] : []),
    ...(events.data ?? []).map((e) => ({ id: `status-${e.id}`, at: e.at, label: e.from_status ? `${e.from_status} to ${e.to_status}` : e.to_status })),
    ...(activity.data ?? []).map((e) => ({ id: `action-${e.id}`, at: e.at, label: activityLabels[e.action] })),
  ].filter((e) => e.label).sort((a, b) => Date.parse(b.at) - Date.parse(a.at));

  return (
    <>
      <Link to="/jobs" className="mb-3 inline-flex items-center gap-1 text-text-secondary hover:underline"><ArrowLeft className="size-4" aria-hidden />Jobs</Link>
      <PageHeader
        title={jobTitle(data)}
        description={<span className="inline-flex flex-wrap items-center gap-3">{[data.location, data.work_mode].filter(Boolean).join(", ")}<StatusPill status={data.status} />{isSafeHttps(data.url) ? <a className="inline-flex items-center gap-1 text-accent-text underline" href={data.url} target="_blank" rel="noopener noreferrer">Open posting<ExternalLink className="size-3" aria-hidden /><span className="sr-only"> (opens in a new tab)</span></a> : null}{board ? <span className="text-meta">Source {board}</span> : null}</span>}
      />
      <div className="grid gap-6 lg:grid-cols-[1fr_24rem]">
        <FitPanel job={data} score={scores.data?.[0]} evaluation={evaluation.data} evaluationMissing={evaluation.isSuccess && evaluation.data === null} />
        <div className="flex flex-col gap-6">
          <Card aria-labelledby="handoff-heading">
            <h2 id="handoff-heading" className="text-base font-medium">Apply yourself</h2>
            <p className="mt-2 text-text-secondary">Review the prepared documents, then submit your application on the employerâ€™s site.</p>
            <ol className="mt-3 flex flex-col gap-3">
              <li>
                <Button variant="secondary" onClick={() => reviewed.mutate(jobId, { onSuccess: () => toast("Marked as reviewed.", "success"), onError: (e) => toast(e.message, "error") })} disabled={Boolean(data.reviewed_at) || reviewed.isPending || blocked > 0}>
                  {data.reviewed_at ? "Reviewed" : "I have reviewed the documents"}
                </Button>
                {blocked > 0 ? <p role="alert" className="mt-1 text-meta text-danger">{blocked} blocked claim{blocked > 1 ? "s" : ""} in the CV. Fix them in the CV editor first.</p> : null}
                {data.reviewed_at ? <EvidenceLine>Reviewed {formatDateTime(data.reviewed_at)}</EvidenceLine> : null}
              </li>
              <li>
                {canOpen && target ? (
                  <a className={buttonVariants()} href={target} target="_blank" rel="noopener noreferrer">Open application<ExternalLink aria-hidden /><span className="sr-only"> (opens in a new tab)</span></a>
                ) : (
                  <Button disabled>Open application</Button>
                )}
                {!data.reviewed_at ? <p className="mt-1 text-meta text-text-muted">Available after you review the documents.</p> : null}
              </li>
              <li>
                <Button variant="secondary" disabled={alreadyApplied || patch.isPending} onClick={() => patch.mutate({ id: jobId, patch: { status: "Applied" } }, { onSuccess: () => toast("Recorded as applied.", "success"), onError: (e) => toast(e.message, "error") })}>
                  {alreadyApplied ? "Recorded as applied" : "I applied, record it"}
                </Button>
              </li>
            </ol>
          </Card>
          <DocumentsPanel jobId={jobId} />
          <Card aria-labelledby="guard-heading">
            <h2 id="guard-heading" className="text-base font-medium">Fact guard</h2>
            {guard.data ? <p className="mt-2">{guard.data.ok ? "No blocked claims." : `${blocked} blocked, ${(guard.data.checks ?? []).filter((c) => c.severity === "warn").length} to check.`} <Link className="text-accent-text underline" to={`/cv?job=${jobId}`}>Review in the CV editor</Link></p> : <Skeleton className="mt-2 h-5 w-40" />}
          </Card>
          <FollowUpPanel key={jobId} jobId={jobId} canSchedule={data.status === "Applied"} contacts={contacts.data ?? []} />
          <ContactsCard jobId={jobId} />
          <Card aria-labelledby="timeline-heading">
            <h2 id="timeline-heading" className="text-base font-medium">Timeline</h2>
            <ol className="mt-2 flex flex-col gap-1">
              {timeline.map((e) => <li key={e.id} className="tabular">{formatDateTime(e.at)} Â· {e.label}</li>)}
            </ol>
          </Card>
        </div>
      </div>
    </>
  );
}
