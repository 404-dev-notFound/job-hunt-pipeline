import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call } from "@/api/client";
import type { Source } from "@/api/generated/types";
import { keys, usePatchSources, useSources } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input, Label } from "@/components/ui/input";
import { Card, Skeleton } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { AddSource } from "../AddSource";
import { useWizard } from "../controller";
import { canScan, idsToSwitch, regionGroups, YC_PROVIDER, type RegionGroup } from "../source-groups";
import { StepFrame } from "../StepFrame";

const STEP = 6;
const PAGE = 20;

function EmployerList({ sources, disabled, onToggle }: { sources: Source[]; disabled: boolean; onToggle: (ids: number[], on: boolean) => void }) {
  const [query, setQuery] = useState("");
  const [shown, setShown] = useState(PAGE);
  const matches = sources.filter((s) => `${s.name} ${s.sector ?? ""}`.toLowerCase().includes(query.trim().toLowerCase()));
  return (
    <div className="flex flex-col gap-3">
      <Field id="source-search" label="Find an employer"><Input id="source-search" type="search" value={query} onChange={(e) => { setQuery(e.target.value); setShown(PAGE); }} /></Field>
      <p role="status" className="text-meta text-text-muted">{matches.length} employers</p>
      <ul className="flex flex-col divide-y divide-border">
        {matches.slice(0, shown).map((source) => (
          <li key={source.id} className="flex items-center gap-3 py-2">
            <Switch id={`source-${source.id}`} checked={source.enabled ?? false} disabled={disabled || !canScan(source)} onCheckedChange={(on) => onToggle([source.id], on)} />
            <Label htmlFor={`source-${source.id}`} className="min-w-0 flex-1 font-normal break-words">{source.name}</Label>
            <span className="text-meta text-text-muted">{canScan(source) ? (source.sector ?? "").replaceAll("-", " ") : "cannot be read yet"}</span>
          </li>
        ))}
      </ul>
      {matches.length > shown ? <div><Button size="sm" variant="secondary" onClick={() => setShown((n) => n + PAGE)}>Show more</Button></div> : null}
    </div>
  );
}

function RegionSwitch({ group, disabled, onToggle }: { group: RegionGroup; disabled: boolean; onToggle: (ids: number[], on: boolean) => void }) {
  const on = group.sources.filter((s) => s.enabled).length;
  return (
    <div className="flex items-start gap-3">
      <Switch id={`region-${group.region}`} checked={on > 0} disabled={disabled} aria-describedby={`region-${group.region}-note`} onCheckedChange={(next) => onToggle(idsToSwitch(group, next), next)} />
      <div>
        <Label htmlFor={`region-${group.region}`}>{group.name}</Label>
        <p id={`region-${group.region}-note`} className="text-text-secondary">{on} of {group.sources.length} employers on</p>
      </div>
    </div>
  );
}

export function SourcesStep() {
  const { block, finish, settings } = useWizard();
  const client = useQueryClient();
  const sources = useSources();
  const patch = usePatchSources();
  const { toast } = useAnnouncer();
  const [adding, setAdding] = useState(false);
  const all = sources.data ?? [];
  const groups = regionGroups(all);
  const yc = all.find((s) => s.provider === YC_PROVIDER);
  const custom = all.filter((s) => s.scope === "custom" && s.provider !== YC_PROVIDER);
  const busy = patch.isPending || adding;

  const toggle = (ids: number[], enabled: boolean) => {
    if (ids.length) patch.mutate({ source_ids: ids, enabled }, { onError: (e) => toast(friendlyError(e), "error") });
  };
  const toggleYc = async (on: boolean) => {
    if (yc) return toggle([yc.id], on);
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
    const { t2 = false, t3 = false, t4 = false } = settings.sources_tiers ?? {};
    const tiers = { t2, t3, t4 };
    const saved = block("sources");
    // Switches on this screen are saved at once through /api/sources; the wizard only records that the step is done.
    void finish(STEP, { sources: { disabled_seed_ids: saved.disabled_seed_ids ?? [], tiers, tos_acknowledged: Object.entries(tiers).filter(([, on]) => on).map(([tier]) => tier) } });
  };

  return (
    <StepFrame number={STEP} intro="These are the public careers pages the app checks. The list starts with employers in the UAE. Changes here are saved right away." primary={{ label: "Continue", disabled: busy || !sources.data, onClick: next }}>
      {sources.isError ? <p role="alert" className="text-danger">{friendlyError(sources.error)}</p> : null}
      {sources.isPending ? <div role="status" aria-label="Loading sources"><Skeleton className="h-40 w-full" /></div> : null}
      {sources.data ? (
        <>
          <Card aria-labelledby="regions-heading" className="flex flex-col gap-4">
            <h3 id="regions-heading" className="text-base font-medium">Regions</h3>
            {groups.map((group) => <RegionSwitch key={group.region} group={group} disabled={busy} onToggle={toggle} />)}
            <div className="flex items-start gap-3">
              <Switch id="yc-remote" checked={yc?.enabled ?? false} disabled={busy} aria-describedby="yc-remote-note" onCheckedChange={(on) => void toggleYc(on)} />
              <div>
                <Label htmlFor="yc-remote">Y Combinator, remote jobs</Label>
                <p id="yc-remote-note" className="text-text-secondary">Remote jobs at startups, from Y Combinator's public jobs pages.</p>
              </div>
            </div>
          </Card>
          {custom.length ? (
            <Card aria-labelledby="custom-heading">
              <h3 id="custom-heading" className="text-base font-medium">Employers you added</h3>
              <ul className="mt-2 flex flex-col divide-y divide-border">
                {custom.map((source) => (
                  <li key={source.id} className="flex items-center gap-3 py-2">
                    <Switch id={`source-${source.id}`} checked={source.enabled ?? false} disabled={busy} onCheckedChange={(on) => toggle([source.id], on)} />
                    <Label htmlFor={`source-${source.id}`} className="font-normal break-words">{source.name}</Label>
                  </li>
                ))}
              </ul>
            </Card>
          ) : null}
          <AddSource />
          <details className="rounded-card border border-border bg-surface p-5">
            <summary className="cursor-pointer text-base font-medium">Choose single employers</summary>
            <div className="mt-3"><EmployerList sources={groups.flatMap((g) => g.sources)} disabled={busy} onToggle={toggle} /></div>
          </details>
        </>
      ) : null}
    </StepFrame>
  );
}
