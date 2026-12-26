import { useMemo, useState } from "react";
import type { RunDetail, RunSourceResult } from "@/api/generated/types";
import { Input, Label } from "@/components/ui/input";
import { Table, Td, Th } from "@/components/ui/misc";
import { groupOf, SOURCE_GROUPS, sourceNote, type SourceGroup } from "./labels";
import { StateBadge } from "./RunStatusBadge";

const GROUP = Object.fromEntries(SOURCE_GROUPS.map((g) => [g.key, g])) as Record<SourceGroup, (typeof SOURCE_GROUPS)[number]>;
const FAILED_FIRST: SourceGroup[] = SOURCE_GROUPS.map((g) => g.key);

function Row({ source }: { source: RunSourceResult }) {
  const { label, tone } = GROUP[groupOf(source)];
  return (
    <tr>
      <Td className="font-medium">{source.name}</Td>
      <Td><StateBadge text={label} tone={tone} /></Td>
      <Td className="tabular">{source.postings_found}</Td>
      <Td className="tabular">{source.postings_recent}</Td>
      <Td className="tabular">{source.postings_new}</Td>
      <Td className="tabular">{source.pages_read}</Td>
      <Td className="min-w-64 py-2 text-text-secondary">
        {sourceNote(source)}
        {source.error_code && groupOf(source) === "failed" ? <span className="ml-1 font-mono text-meta text-text-muted">({source.error_code})</span> : null}
      </Td>
    </tr>
  );
}

export function SourcesTable({ run }: { run: RunDetail }) {
  const [filter, setFilter] = useState<SourceGroup | "all">("all");
  const [search, setSearch] = useState("");
  const sources = useMemo(
    () => [...(run.sources ?? [])].sort((a, b) => FAILED_FIRST.indexOf(groupOf(a)) - FAILED_FIRST.indexOf(groupOf(b)) || a.name.localeCompare(b.name)),
    [run.sources],
  );
  const wanted = search.trim().toLowerCase();
  const shown = sources.filter((s) => (filter === "all" || groupOf(s) === filter) && s.name.toLowerCase().includes(wanted));
  const options = [{ key: "all" as const, label: "All" }, ...SOURCE_GROUPS];
  const count = (key: SourceGroup | "all") => (key === "all" ? sources.length : sources.filter((s) => groupOf(s) === key).length);

  if (sources.length === 0) {
    return <p className="mt-3 text-text-secondary">{run.active ? "No source has answered yet." : "There are no details per source for this run. They are kept for the newest 50 scans, starting with the version that added this page."}</p>;
  }
  return (
    <>
      <p className="mt-1 text-text-secondary">Only recent postings, from the last few days, go on to the filters. New ones were not seen in an earlier scan.</p>
      <div className="my-3 flex flex-wrap items-center gap-3">
        <div role="group" aria-label="Show sources" className="flex flex-wrap gap-1 rounded-control bg-surface-2 p-1">
          {options.map(({ key, label }) => (
            <button key={key} type="button" aria-pressed={filter === key} onClick={() => setFilter(key)} className="inline-flex h-7 items-center rounded-chip px-3 text-sm font-medium text-text-secondary aria-pressed:bg-surface aria-pressed:text-text">
              {label} ({count(key)})
            </button>
          ))}
        </div>
        <Label htmlFor="source-search" className="sr-only">Search sources</Label>
        <Input id="source-search" className="w-56" placeholder="Search sources" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      {shown.length === 0 ? <p className="text-text-secondary">No source matches.</p> : (
        <Table aria-label="Sources in this run">
          <thead><tr><Th>Source</Th><Th>Result</Th><Th>On the board</Th><Th>Recent</Th><Th>New</Th><Th>Pages</Th><Th>What happened</Th></tr></thead>
          <tbody>{shown.map((source) => <Row key={source.source_id} source={source} />)}</tbody>
        </Table>
      )}
    </>
  );
}
