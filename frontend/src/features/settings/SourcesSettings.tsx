import { useSetTiers, useSettings, useSources } from "@/api/hooks";
import type { SourceTiers } from "@/api/generated/types";
import { ErrorNotice } from "@/components/app/primitives";
import { Card, Skeleton } from "@/components/ui/misc";
import { Label } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { SourceManager } from "@/features/sources/SourceManager";
import { JobBoards } from "@/features/sources/JobBoards";
import { AddSource } from "@/features/wizard/AddSource";
import { useAnnouncer } from "@/lib/announcer";

const TIERS: Array<{ key: keyof SourceTiers; name: string; text: string; warning?: string }> = [
  { key: "t0", name: "Paste, URL and file import", text: "Postings you add yourself." },
  { key: "t1", name: "Job alerts", text: "Google Alerts feeds and your own Gmail alerts." },
  { key: "t2", name: "Browser extension", text: "Save postings from pages you open.", warning: "Some sites forbid automated tools in their terms. You carry that risk." },
  { key: "t3", name: "Guest search tool", text: "Low-volume public searches from a helper script.", warning: "This can break a site's terms of use and may get your IP blocked. Off by default." },
  { key: "t4", name: "Browser profile helper", text: "Reads pages in a dedicated browser profile.", warning: "This can break a site's terms of use and may get your accounts restricted. Off by default." },
];

export function SourcesSettings() {
  const settings = useSettings();
  const setTiers = useSetTiers();
  const sources = useSources();
  const { toast } = useAnnouncer();
  const tiers = settings.data?.sources_tiers;

  return (
    <div className="flex flex-col gap-6">
      <Card aria-labelledby="tiers-heading">
        <h2 id="tiers-heading" className="text-base font-medium">Where postings come from</h2>
        <ul className="mt-3 flex flex-col divide-y divide-border">
          {TIERS.map((tier) => (
            <li key={tier.key} className="flex items-start gap-3 py-3">
              <Switch
                id={`tier-${tier.key}`}
                checked={tiers?.[tier.key] ?? false}
                disabled={!tiers}
                onCheckedChange={(checked) => tiers && setTiers.mutate({ ...tiers, [tier.key]: checked }, { onError: (e) => toast(e.message, "error") })}
              />
              <div>
                <Label htmlFor={`tier-${tier.key}`}>{tier.name}</Label>
                <p className="text-text-secondary">{tier.text}</p>
                {tier.warning ? <p className="mt-1 text-warning">{tier.warning}</p> : null}
              </div>
            </li>
          ))}
        </ul>
      </Card>
      <Card aria-labelledby="sources-heading">
        <h2 id="sources-heading" className="mb-3 text-base font-medium">Job sources</h2>
        {sources.isError ? <ErrorNotice error={sources.error} retry={() => void sources.refetch()} /> : null}
        {sources.isPending ? <div role="status" aria-label="Loading sources"><Skeleton className="h-40 w-full" /></div> : null}
        {sources.data ? <SourceManager sources={sources.data} /> : null}
      </Card>
      {sources.data ? <JobBoards sources={sources.data} /> : null}
      <AddSource />
    </div>
  );
}
