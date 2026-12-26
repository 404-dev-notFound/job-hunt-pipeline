import { ExternalLink } from "lucide-react";
import { useState } from "react";
import type { Source } from "@/api/generated/types";
import { usePatchSources } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input, Label } from "@/components/ui/input";
import { Badge } from "@/components/ui/misc";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { formatDateTime } from "@/lib/jobs";
import { ALL, applyFilters, canScan, countStates, facetName, facetOptions, idsToSwitch, NO_FILTERS, SOURCE_STATES, sourceState, stateHint, type Facet, type Filters } from "./state";

const PAGE = 25;
const FACETS: ReadonlyArray<{ facet: Facet; label: string }> = [{ facet: "sector", label: "Sector" }, { facet: "region", label: "Region" }, { facet: "provider", label: "Job site type" }];
const companies = (n: number): string => (n === 1 ? "1 company" : `${n} companies`);

function FilterSelect({ id, label, value, options, onChange }: { id: string; label: string; value: string; options: Array<{ value: string; name: string; count: number }>; onChange: (value: string) => void }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <label id={`${id}-label`} htmlFor={id} className="text-sm font-medium">{label}</label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} aria-labelledby={`${id}-label ${id}`} className="w-full min-w-0"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All</SelectItem>
          {options.map((o) => <SelectItem key={o.value} value={o.value}>{o.name} ({o.count})</SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  );
}

function SourceRow({ source, busy, onSwitch }: { source: Source; busy: boolean; onSwitch: (ids: number[], on: boolean) => void }) {
  const state = sourceState(source);
  const { label, tone } = SOURCE_STATES[state];
  const hint = stateHint(source, state);
  const read = formatDateTime(source.last_ok_at);
  const failed = !source.enabled && Boolean(source.auto_disabled) && canScan(source);
  return (
    <li className="flex items-start gap-3 py-3">
      <Switch id={`source-${source.id}`} checked={source.enabled ?? false} disabled={busy || (!canScan(source) && !source.enabled)} aria-describedby={`source-${source.id}-state`} onCheckedChange={(on) => onSwitch([source.id], on)} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <Label htmlFor={`source-${source.id}`} className="min-w-0 break-words">{source.name}</Label>
          <Badge tone={tone}>{label}</Badge>
        </div>
        <p id={`source-${source.id}-state`} className="mt-1 text-meta text-text-secondary">
          {[source.sector ? `${facetName("sector", source.sector)}.` : "", hint, read ? `Last read ${read}.` : ""].filter(Boolean).join(" ")}
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1">
          {source.careers_url ? (
            <a className="inline-flex min-h-6 items-center gap-1 text-meta underline" href={source.careers_url} target="_blank" rel="noopener noreferrer" aria-label={`Open the careers page of ${source.name} in a new tab`}>
              Careers page<ExternalLink className="size-3" aria-hidden />
            </a>
          ) : null}
          {failed ? <Button size="sm" variant="secondary" disabled={busy} aria-label={`Re-enable ${source.name}`} onClick={() => onSwitch([source.id], true)}>Re-enable</Button> : null}
        </div>
      </div>
    </li>
  );
}

/** All companies with their state: search, filter, and switch one, a group or everything. Every change is saved at once. */
export function SourceManager({ sources: all, disabled = false }: { sources: readonly Source[]; disabled?: boolean }) {
  const patch = usePatchSources();
  const { toast } = useAnnouncer();
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [shown, setShown] = useState(PAGE);
  const [last, setLast] = useState<{ ids: number[]; on: boolean } | null>(null);

  // Companies the user added come first, so a new one is not hidden at the end of a long list.
  const sources = all.filter((s) => !s.retired).sort((a, b) => Number(b.scope === "custom") - Number(a.scope === "custom"));
  const matches = applyFilters(sources, filters);
  const states = countStates(sources);
  const filtered = matches.length !== sources.length;
  const toOn = idsToSwitch(matches, true);
  const toOff = idsToSwitch(matches, false);
  const failed = sources.filter((s) => sourceState(s) === "turned_off").map((s) => s.id);
  const busy = disabled || patch.isPending;
  const unread = matches.filter((s) => !s.enabled).length - toOn.length;

  const update = (change: Partial<Filters>) => {
    setFilters((f) => ({ ...f, ...change }));
    setShown(PAGE);
  };
  const change = (ids: number[], on: boolean, undoable: boolean) =>
    patch.mutate({ source_ids: ids, enabled: on }, { onSuccess: () => setLast(undoable ? { ids, on } : null), onError: (e) => toast(friendlyError(e), "error") });

  return (
    <div className="flex flex-col gap-4">
      <div>
        <p className="font-medium" data-testid="selected-count">{sources.filter((s) => s.enabled).length} of {sources.length} selected</p>
        <p className="text-text-secondary" data-testid="source-summary">{states.map(([state, n]) => `${n} ${SOURCE_STATES[state].count}`).join(", ")}.</p>
      </div>
      {failed.length ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-warning p-3">
          <p>{failed.length === 1 ? "1 company was" : `${failed.length} companies were`} turned off by the app after repeated failures, for example while your internet was down.</p>
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => change(failed, true, true)}>Re-enable all {failed.length}</Button>
        </div>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field id="source-search" label="Find a company"><Input id="source-search" type="search" value={filters.query} onChange={(e) => update({ query: e.target.value })} /></Field>
        <FilterSelect id="source-state" label="Status" value={filters.state} options={states.map(([value, count]) => ({ value, name: SOURCE_STATES[value].label, count }))} onChange={(state) => update({ state })} />
        {FACETS.map(({ facet, label }) => <FilterSelect key={facet} id={`source-${facet}`} label={label} value={filters[facet]} options={facetOptions(sources, facet)} onChange={(value) => update({ [facet]: value })} />)}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" disabled={busy || !toOn.length} onClick={() => change(toOn, true, true)}>{filtered ? `Select these (${toOn.length})` : "Select all"}</Button>
        <Button size="sm" variant="secondary" disabled={busy || !toOff.length} onClick={() => change(toOff, false, true)}>{filtered ? `Deselect these (${toOff.length})` : "Select none"}</Button>
        {filtered ? <Button size="sm" variant="ghost" onClick={() => update(NO_FILTERS)}>Clear filters</Button> : null}
      </div>
      <div role="status" className="flex flex-wrap items-center gap-2 text-meta text-text-muted">
        <span>{companies(matches.length)} listed.{unread > 0 ? ` ${unread} cannot be scanned and stay off.` : ""}{last ? ` ${companies(last.ids.length)} turned ${last.on ? "on" : "off"}.` : ""}</span>
        {last ? <Button size="sm" variant="ghost" disabled={busy} onClick={() => change(last.ids, !last.on, false)}>Undo</Button> : null}
      </div>
      <ul aria-label="Companies" className="flex flex-col divide-y divide-border border-t border-border">
        {matches.slice(0, shown).map((source) => <SourceRow key={source.id} source={source} busy={busy} onSwitch={(ids, on) => change(ids, on, false)} />)}
      </ul>
      {matches.length > shown ? <div><Button size="sm" variant="secondary" onClick={() => setShown((n) => n + PAGE)}>Show more</Button></div> : null}
    </div>
  );
}
