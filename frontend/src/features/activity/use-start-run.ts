import { ApiError } from "@/api/client";
import { useRunNow } from "@/api/hooks";
import { useAnnouncer } from "@/lib/announcer";

/** Queues a run and says where to watch it. The link is a hash address, because notifications live outside the router. */
export function useStartRun() {
  const runNow = useRunNow();
  const { toast } = useAnnouncer();
  const start = (dryRun: boolean, onQueued?: (runId: number) => void) =>
    runNow.mutate(dryRun, {
      onSuccess: (run) => {
        toast(dryRun ? "Dry run queued. No documents will be written." : "Scan queued.", "success", { href: `#/activity/${run.id}`, label: "Watch it live" });
        onQueued?.(run.id);
      },
      onError: (error) => {
        const busy = error instanceof ApiError && error.status === 409;
        toast(busy ? "A run is already in progress." : error.message, busy ? "info" : "error", busy ? { href: "#/activity", label: "Open Activity" } : undefined);
      },
    });
  return { start, isPending: runNow.isPending, queued: runNow.data };
}
