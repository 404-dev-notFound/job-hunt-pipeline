import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call } from "@/api/client";
import { keys, usePatchSources, useSources } from "@/api/hooks";
import { Label } from "@/components/ui/input";
import { Card, Skeleton } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { SourceManager } from "@/features/sources/SourceManager";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { tiersBlock } from "../api";
import { AddSource } from "../AddSource";
import { useWizard } from "../controller";
import { YC_PROVIDER } from "../source-groups";
import { StepFrame } from "../StepFrame";

const STEP = 6;

export function SourcesStep() {
  const { block, finish } = useWizard();
  const client = useQueryClient();
  const sources = useSources();
  const patch = usePatchSources();
  const { toast } = useAnnouncer();
  const [adding, setAdding] = useState(false);
  const all = sources.data ?? [];
  const yc = all.find((s) => s.provider === YC_PROVIDER);
  const busy = patch.isPending || adding;

  const toggleYc = async (on: boolean) => {
    if (yc) return patch.mutate({ source_ids: [yc.id], enabled: on }, { onError: (e) => toast(friendlyError(e), "error") });
    setAdding(true);
    try {
      // The provider's own default pages are the remote ones, so no address is needed here.
      await call("post_api_sources_custom", { body: { name: "Y Combinator remote jobs", kind: "careers_page", provider: YC_PROVIDER, entry: { name: "Y Combinator remote jobs" }, location_policy: "remote_ok_if_region_allows" } });
      await client.invalidateQueries({ queryKey: keys.sources });
    } catch (e) {
      toast(friendlyError(e), "error");
    } finally {
      setAdding(false);
    }
  };
  const next = () => {
    const saved = block("sources");
    // Switches on this screen are saved at once through /api/sources; the wizard only records that the step is done.
    // The tiers are the live ones at the moment of saving, so a tier switched on in Settings or another tab stays on.
    void finish(STEP, { sources: ({ settings: live }) => ({ disabled_seed_ids: saved.disabled_seed_ids ?? [], ...tiersBlock(live.sources_tiers) }) });
  };

  return (
    <StepFrame number={STEP} intro="These are the public careers pages the app checks. The list starts with employers in the UAE. Changes here are saved right away." primary={{ label: "Continue", editLabel: "Done", disabled: busy || !sources.data, onClick: next }}>
      {sources.isError ? <p role="alert" className="text-danger">{friendlyError(sources.error)}</p> : null}
      {sources.isPending ? <div role="status" aria-label="Loading sources"><Skeleton className="h-40 w-full" /></div> : null}
      {sources.data ? (
        <>
          <Card aria-labelledby="companies-heading">
            <h3 id="companies-heading" className="mb-3 text-base font-medium">Companies</h3>
            <SourceManager sources={all} disabled={busy} />
          </Card>
          <Card aria-label="Startups" className="flex items-start gap-3">
            <Switch id="yc-remote" checked={yc?.enabled ?? false} disabled={busy} aria-describedby="yc-remote-note" onCheckedChange={(on) => void toggleYc(on)} />
            <div>
              <Label htmlFor="yc-remote">Y Combinator, remote jobs</Label>
              <p id="yc-remote-note" className="text-text-secondary">Remote jobs at startups, from Y Combinator's public jobs pages.</p>
            </div>
          </Card>
          <AddSource />
        </>
      ) : null}
    </StepFrame>
  );
}
