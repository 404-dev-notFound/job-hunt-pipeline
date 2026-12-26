import { useState } from "react";
import { call, urlFor } from "@/api/client";
import { waitForTask } from "@/api/hooks";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { RunLogs } from "./RunLogs";

export const DELETE_PHRASE = "DELETE EVERYTHING";

function DeleteEverything() {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const { toast } = useAnnouncer();
  const matches = typed === DELETE_PHRASE;
  const run = async () => {
    setBusy(true);
    try {
      const ref = await call("post_api_delete_everything", { body: { confirm: DELETE_PHRASE } });
      const task = await waitForTask(ref.task_id);
      toast(task.status === "succeeded" ? "Everything was deleted from this computer." : "Deleting failed. Nothing more was changed.", task.status === "succeeded" ? "success" : "error");
      setOpen(false);
    } catch (error) {
      toast(error instanceof Error ? error.message : "Deleting failed.", "error");
    } finally {
      setBusy(false);
      setTyped("");
    }
  };
  return (
    <>
      <Button variant="danger" onClick={() => setOpen(true)}>Delete everything</Button>
      <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) setTyped(""); }}>
        <DialogContent>
          <DialogTitle className="text-lg font-medium">Delete everything?</DialogTitle>
          <DialogDescription className="text-text-secondary">
            This removes your jobs, CV, facts, documents, settings and saved keys from this computer. It cannot be undone. Export first if you want a copy.
          </DialogDescription>
          <Field id="confirm-phrase" label={`Type ${DELETE_PHRASE} to confirm`}>
            <Input id="confirm-phrase" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" spellCheck={false} />
          </Field>
          <div className="flex justify-end gap-2">
            <DialogClose asChild><Button variant="secondary">Cancel</Button></DialogClose>
            <Button variant="danger" disabled={!matches || busy} onClick={() => void run()}>Delete everything</Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

export function PrivacySettings() {
  const { toast } = useAnnouncer();
  const [exportDoc, setExportDoc] = useState<number | null>(null);
  const [exporting, setExporting] = useState(false);

  const runExport = async () => {
    setExporting(true);
    try {
      const ref = await call("post_api_export");
      const task = await waitForTask(ref.task_id);
      const id = Number(task.result?.document_id);
      if (task.status === "succeeded" && Number.isInteger(id)) {
        setExportDoc(id);
        toast("Your export is ready to download.", "success");
      } else toast("The export failed.", "error");
    } catch (error) {
      toast(error instanceof Error ? error.message : "The export failed.", "error");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <RunLogs />
      <Card aria-labelledby="export-heading">
        <h2 id="export-heading" className="text-base font-medium">Your data</h2>
        <p className="mt-1 text-text-secondary">Export everything except your saved keys as a zip file, or remove it all.</p>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <Button variant="secondary" onClick={() => void runExport()} disabled={exporting}>{exporting ? "Preparing export" : "Export my data"}</Button>
          {exportDoc !== null ? <a className={buttonVariants()} href={urlFor("get_api_documents_id_download", { path: { id: exportDoc } })} download>Download export</a> : null}
          <DeleteEverything />
        </div>
      </Card>
    </div>
  );
}
