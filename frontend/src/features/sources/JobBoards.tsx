import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { call } from "@/api/client";
import type { JobBoard, Source } from "@/api/generated/types";
import { keys, usePatchSources } from "@/api/hooks";
import { Field, Input, Label } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { friendlyError } from "@/lib/friendly-error";
import { useJobBoards } from "./BoardAttribution";
import { canScan } from "./state";

function BoardLink({ board }: { board: JobBoard }) {
  return <a className="text-accent-text underline" href={board.url} target="_blank" rel="noopener noreferrer">Open website<span className="sr-only"> for {board.name}</span></a>;
}

export function JobBoards({ sources }: { sources: readonly Source[] }) {
  const boards = useJobBoards();
  const client = useQueryClient();
  const patch = usePatchSources();
  const add = useMutation({
    mutationFn: (board: NonNullable<JobBoard["scan"]>) => call("post_api_sources_custom", { body: board }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.sources }),
  });
  const [search, setSearch] = useState("");
  const catalog = boards.data ?? [];
  const seedIds = new Set(sources.filter((source) => !source.retired && source.provider).map((source) => source.seed_id));
  const matches = catalog.filter((b) => !b.scan && (!b.seed_id || !seedIds.has(b.seed_id)) && `${b.name} ${b.group}`.toLowerCase().includes(search.trim().toLowerCase()));
  const busy = patch.isPending || add.isPending;
  const error = boards.error ?? patch.error ?? add.error;

  return (
    <Card aria-labelledby="job-boards-heading">
      <h2 id="job-boards-heading" className="text-base font-medium">Job boards</h2>
      {boards.isPending ? <p className="mt-2 text-text-secondary" role="status">Loading job boards</p> : null}
      {error ? <p className="mt-2 text-danger" role="alert">{friendlyError(error)}</p> : null}
      {catalog.length ? <>
        <p className="mt-2 text-text-secondary">Turn on the boards you want the scanner to check. Job location filters also apply to these results.</p>
        <ul className="mt-3 divide-y divide-border">
          {catalog.flatMap((board) => {
            const scan = board.scan;
            const source = sources.find((candidate) => !candidate.retired && (board.seed_id
              ? candidate.seed_id === board.seed_id && candidate.provider
              : scan && candidate.provider === scan.provider && (candidate.name === scan.name || scan.provider === "yc-jobs")));
            if (!scan && !source) return [];
            const label = scan?.provider === "yc-jobs" ? "Y Combinator, remote jobs" : board.name;
            const id = `board-${board.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
            return [
              <li className="flex items-start gap-3 py-3" key={board.name}>
                <Switch id={id} checked={source?.enabled ?? false} disabled={busy || Boolean(source && !source.enabled && !canScan(source))}
                  onCheckedChange={(on) => { if (source) patch.mutate({ source_ids: [source.id], enabled: on }); else if (scan) add.mutate(scan); }} />
                <div className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-3 gap-y-1">
                  <Label htmlFor={id}>{label}</Label>
                  <BoardLink board={board} />
                  {board.note ? <p className="basis-full text-meta text-text-secondary">{board.note}</p> : null}
                </div>
              </li>,
            ];
          })}
        </ul>
        <details className="mt-3 border-t border-border pt-3">
          <summary className="cursor-pointer font-medium">Boards for manual import</summary>
          <p className="my-3 text-text-secondary">LinkedIn, Indeed and Glassdoor are manual sources. For LinkedIn and Indeed, you can also connect email alerts in <Link to="/setup/7" className="text-accent-text underline">Gmail alerts</Link>. Open a posting, then use Import posting on the <Link to="/jobs" className="text-accent-text underline">Jobs page</Link>. You can also use the browser extension where the site permits it.</p>
          <Field id="job-board-search" label="Find a board">
            <Input id="job-board-search" type="search" value={search} onChange={(e) => setSearch(e.target.value)} />
          </Field>
          {matches.length ? <ul className="mt-3 divide-y divide-border">
            {matches.map((board) => (
              <li key={board.name} className="flex flex-wrap justify-between gap-2 py-2">
                <span>{board.name} <span className="text-meta text-text-secondary">Â· {board.group}</span></span>
                <BoardLink board={board} />
                {board.note ? <p className="basis-full text-meta text-text-secondary">{board.note}</p> : null}
              </li>
            ))}
          </ul> : <p className="mt-3 text-text-secondary">No matching job boards.</p>}
        </details>
      </> : null}
    </Card>
  );
}
