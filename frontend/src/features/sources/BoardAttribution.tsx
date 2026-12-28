import { useQuery } from "@tanstack/react-query";
import { call } from "@/api/client";
import type { Job, JobBoard } from "@/api/generated/types";

export function useJobBoards() {
  return useQuery({ queryKey: ["job-boards"], queryFn: () => call("get_api_sources_job_boards"), staleTime: Infinity });
}

export function boardForPosting(boards: JobBoard[], value: string | null | undefined): string | undefined {
  if (!value) return undefined;
  try {
    const host = new URL(value).hostname.replace(/^www\./, "");
    return boards.find((board) => (board.scan || board.seed_id) && new URL(board.url).hostname.replace(/^www\./, "") === host)?.name;
  } catch {
    return undefined;
  }
}

export function BoardAttribution({ jobs }: { jobs: Job[] }) {
  const boards = useJobBoards().data ?? [];
  const credited = new Set(jobs.map((job) => boardForPosting(boards, job.url)));
  const visible = boards.filter((board) => credited.has(board.name));
  if (!visible.length) return null;
  return <p className="mb-3 flex flex-wrap items-center gap-x-3 text-meta text-text-secondary">
    <span>Job board sources</span>
    {visible.map((board) => <a key={board.name} href={board.url} className="text-accent-text underline"
      target="_blank" rel="noopener noreferrer">{board.name}</a>)}
  </p>;
}
