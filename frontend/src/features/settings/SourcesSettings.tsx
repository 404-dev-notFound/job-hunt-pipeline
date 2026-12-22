import { usePatchSources, useSetTiers, useSettings, useSourceHealth, useSources } from "@/api/hooks";
import type { SourceTiers } from "@/api/generated/types";
import { Badge, Card, Table, Td, Th } from "@/components/ui/misc";
import { Label } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { useAnnouncer } from "@/lib/announcer";
import { formatDateTime } from "@/lib/jobs";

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
  const health = useSourceHealth();
  const patch = usePatchSources();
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
        <h2 id="sources-heading" className="text-base font-medium">Sources</h2>
        <Table aria-label="Sources">
          <thead><tr><Th>On</Th><Th>Name</Th><Th>Status</Th><Th>Last success</Th></tr></thead>
          <tbody>
            {(sources.data ?? []).map((source) => {
              const h = health.data?.find((x) => x.source_id === source.id);
              return (
                <tr key={source.id}>
                  <Td><Switch aria-label={`Scan ${source.name}`} checked={source.enabled ?? false} onCheckedChange={(enabled) => patch.mutate({ source_ids: [source.id], enabled }, { onError: (e) => toast(e.message, "error") })} /></Td>
                  <Td>{source.name}</Td>
                  <Td><Badge tone={h?.status === "reachable" ? "success" : h?.status ? "warning" : "neutral"}>{h?.status ?? "not scanned"}</Badge></Td>
                  <Td className="tabular">{formatDateTime(source.last_ok_at) || "never"}</Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      </Card>
    </div>
  );
}
