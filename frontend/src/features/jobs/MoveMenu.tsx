import { MoveRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { USER_STATUSES, jobTitle, type JobStatus } from "@/lib/jobs";
import type { Job } from "@/api/generated/types";

/** The pointer-free alternative to dragging (WCAG 2.5.7): lists every status the user may set. */
export function MoveMenu({ job, onMove }: { job: Job; onMove: (job: Job, status: JobStatus) => void }) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={`Move ${jobTitle(job)} to...`}>
          <MoveRight aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuLabel>Move to...</DropdownMenuLabel>
        {USER_STATUSES.filter((status) => status !== job.status).map((status) => (
          <DropdownMenuItem key={status} onSelect={() => onMove(job, status)}>
            {status}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
