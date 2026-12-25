import { Upload } from "lucide-react";
import { useRef } from "react";
import { useSearchParams } from "react-router";
import { call } from "@/api/client";
import { useBaseCv, useJobs } from "@/api/hooks";
import { EvidenceLine, PageHeader } from "@/components/app/primitives";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useAnnouncer } from "@/lib/announcer";
import { formatDateTime, jobTitle } from "@/lib/jobs";
import { CvFiles } from "./CvFiles";
import { FactCards } from "./FactCards";
import { Suggestions } from "./Suggestions";

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const ACCEPTED = ".pdf,.docx,.tex";

export default function CvPage() {
  const [params, setParams] = useSearchParams();
  const base = useBaseCv();
  const jobs = useJobs();
  const input = useRef<HTMLInputElement>(null);
  const { toast } = useAnnouncer();
  const candidates = (jobs.data?.items ?? []).filter((j) => j.status !== "Needs scoring" && j.status !== "Queued" && j.status !== "Below threshold");
  const jobId = params.get("job") ?? candidates[0]?.job_id;

  const upload = async (file: File | undefined) => {
    if (!file) return;
    if (file.size > MAX_UPLOAD_BYTES) {
      toast("The file is larger than 5 MB.", "error");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    try {
      await call("post_api_cv_upload", { body });
      toast("CV uploaded. Facts will appear for your review shortly.", "success");
      void base.refetch();
    } catch (error) {
      toast(error instanceof Error ? error.message : "Upload failed.", "error");
    }
  };

  return (
    <>
      <PageHeader title="CV" description="Review the facts your documents may use, and the changes the AI suggests for each job." />
      <div className="grid gap-6 xl:grid-cols-2">
        <div className="flex flex-col gap-6">
          <Card aria-labelledby="base-heading">
            <h2 id="base-heading" className="text-base font-medium">Base CV</h2>
            {base.data ? (
              <p className="mt-2">{base.data.file_name}, {base.data.slots} editable slots. <span className="text-text-secondary">Uploaded {formatDateTime(base.data.uploaded_at)}</span></p>
            ) : <p className="mt-2 text-text-secondary">No CV uploaded yet.</p>}
            {base.data?.bootstrap ? <p className="mt-1 text-text-secondary">The app built this CV from your confirmed facts. For your own design, upload your CV as LaTeX.</p> : null}
            <EvidenceLine>Your CV file stays on this computer. Parsing runs through your own AI key.</EvidenceLine>
            <input ref={input} type="file" accept={ACCEPTED} className="sr-only" aria-label="Upload a CV file" onChange={(e) => void upload(e.target.files?.[0])} />
            <Button variant="secondary" className="mt-3" onClick={() => input.current?.click()}><Upload aria-hidden />Upload a CV (PDF, DOCX or TeX, up to 5 MB)</Button>
          </Card>
          <FactCards />
        </div>
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-1">
            <Label htmlFor="cv-job">Job</Label>
            <Select value={jobId ?? ""} onValueChange={(v) => setParams({ job: v })}>
              <SelectTrigger id="cv-job" className="w-full"><SelectValue placeholder="Choose a job" /></SelectTrigger>
              <SelectContent>{candidates.map((j) => <SelectItem key={j.job_id} value={j.job_id}>{jobTitle(j)}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          {jobId ? <CvFiles jobId={jobId} /> : null}
          <Suggestions jobId={jobId} />
        </div>
      </div>
    </>
  );
}
