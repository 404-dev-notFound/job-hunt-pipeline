import { Download } from "lucide-react";
import { urlFor } from "@/api/client";
import type { GuardCheck } from "@/api/generated/types";
import { useGuardReport, useJobDocuments } from "@/api/hooks";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/misc";
import { KIND_LABEL } from "@/features/job-detail/DocumentsPanel";

const pageNote = (checks: readonly GuardCheck[]): string | undefined => checks.find((c) => c.code === "page_count")?.message;

/** What the page fit left out of this CV (backend/jhp/cv/fit.py), so that nothing goes missing unnoticed. */
const fitNotes = (checks: readonly GuardCheck[]): string[] => checks.filter((c) => c.code === "left_out_to_fit" || c.code === "fit_failed").map((c) => c.message);

/** The files to apply with: the PDF first, its LaTeX source second. */
export function CvFiles({ jobId }: { jobId: string }) {
  const docs = useJobDocuments(jobId);
  const guard = useGuardReport(jobId);
  const list = docs.data ?? [];
  const pdf = list.find((d) => d.kind === "tailored_pdf");
  const files = [pdf, list.find((d) => d.kind === "tailored_tex")].filter((d) => d !== undefined);
  const note = pageNote(guard.data?.checks ?? []);
  if (!docs.isSuccess) return null;
  return (
    <Card aria-labelledby="cv-files-heading">
      <h2 id="cv-files-heading" className="text-base font-medium">CV for {jobId}</h2>
      {pdf ? <p className="mt-1 break-all text-text-secondary">{pdf.file_name}{note ? `: ${note}.` : ""}</p> : <p className="mt-1 text-warning">No PDF exists for this job. {list.length ? "It could not be made when the job was prepared." : "The job has not been prepared yet."}</p>}
      {pdf ? fitNotes(guard.data?.checks ?? []).map((text) => <p key={text} className="mt-1 text-text-secondary first-letter:uppercase">{text}.</p>) : null}
      <div className="mt-3 flex flex-wrap gap-2">
        {files.map((d) => (
          <a key={d.id} aria-label={`Download ${KIND_LABEL[d.kind]}`} className={buttonVariants({ variant: d === pdf ? "default" : "ghost" })} href={urlFor("get_api_documents_id_download", { path: { id: d.id } })} download>
            <Download aria-hidden />{KIND_LABEL[d.kind]}
          </a>
        ))}
      </div>
    </Card>
  );
}
