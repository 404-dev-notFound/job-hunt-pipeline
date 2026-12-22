import { useQuery } from "@tanstack/react-query";
import { Download, Eye } from "lucide-react";
import { useState } from "react";
import { fetchDocumentText, urlFor } from "@/api/client";
import type { DocumentInfo } from "@/api/generated/types";
import { useJobDocuments } from "@/api/hooks";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/misc";

const KIND_LABEL: Record<DocumentInfo["kind"], string> = {
  cv_upload: "CV upload",
  base_cv_tex: "Base CV source",
  tailored_tex: "Tailored CV source",
  tailored_pdf: "Tailored CV (PDF)",
  answers_md: "Application answers (draft)",
  outreach_md: "Outreach draft",
  cover_md: "Cover letter (draft)",
  launch_html: "Launch pack",
  export_zip: "Export",
};
const TEXT_KINDS: ReadonlyArray<DocumentInfo["kind"]> = ["answers_md", "outreach_md", "cover_md"];
const MAX_PREVIEW_CHARS = 20000;

/** Drafts render as plain text in a <pre>: never as HTML, whatever the posting or the model wrote. */
function TextPreview({ doc }: { doc: DocumentInfo }) {
  const text = useQuery({ queryKey: ["document-text", doc.id], queryFn: ({ signal }) => fetchDocumentText(doc.id, signal) });
  if (text.isLoading) return <p role="status" className="text-text-muted">Loading draft</p>;
  if (text.isError) return <p role="alert" className="text-danger">The draft could not be loaded.</p>;
  return <pre aria-label={`${KIND_LABEL[doc.kind]} text`} className="max-h-72 overflow-auto rounded-control bg-surface-2 p-3 text-dense whitespace-pre-wrap">{(text.data ?? "").slice(0, MAX_PREVIEW_CHARS)}</pre>;
}

export function DocumentsPanel({ jobId }: { jobId: string }) {
  const docs = useJobDocuments(jobId);
  const [open, setOpen] = useState<number | null>(null);
  return (
    <Card aria-labelledby="docs-heading">
      <h2 id="docs-heading" className="text-base font-medium">Documents (prepared, not sent)</h2>
      {docs.isLoading ? <p role="status" className="mt-2 text-text-muted">Loading documents</p> : null}
      {docs.data?.length === 0 ? <p className="mt-2 text-text-secondary">No documents have been prepared for this job.</p> : null}
      <ul className="mt-3 flex flex-col gap-3">
        {(docs.data ?? []).map((doc) => (
          <li key={doc.id} className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                <span className="font-medium">{KIND_LABEL[doc.kind]}</span>
                <span className="ml-2 text-meta text-text-muted">{doc.file_name}</span>
              </span>
              <span className="flex gap-1">
                {TEXT_KINDS.includes(doc.kind) ? (
                  <Button variant="ghost" size="sm" aria-label={`${open === doc.id ? "Hide" : "Preview"} ${KIND_LABEL[doc.kind]}`} aria-expanded={open === doc.id} onClick={() => setOpen(open === doc.id ? null : doc.id)}>
                    <Eye aria-hidden />{open === doc.id ? "Hide" : "Preview"}
                  </Button>
                ) : null}
                <a aria-label={`Download ${KIND_LABEL[doc.kind]}`} className={buttonVariants({ variant: "ghost", size: "sm" })} href={urlFor("get_api_documents_id_download", { path: { id: doc.id } })} download>
                  <Download aria-hidden />Download
                </a>
              </span>
            </div>
            {open === doc.id ? <TextPreview doc={doc} /> : null}
          </li>
        ))}
      </ul>
    </Card>
  );
}
