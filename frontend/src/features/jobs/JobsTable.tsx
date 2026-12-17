import { Link } from "react-router";
import type { Job } from "@/api/generated/types";
import { ScoreMeter, StatusPill } from "@/components/app/primitives";
import { Table, Td, Th } from "@/components/ui/misc";
import { formatDate, jobTitle, type JobStatus } from "@/lib/jobs";
import { MoveMenu } from "./MoveMenu";

export function JobsTable({ jobs, onMove }: { jobs: Job[]; onMove: (job: Job, status: JobStatus) => void }) {
  const sorted = [...jobs].sort((a, b) => (b.score_5 ?? -1) - (a.score_5 ?? -1));
  return (
    <Table aria-label="Jobs">
      <thead>
        <tr>
          <Th>Fit</Th>
          <Th>Role</Th>
          <Th>Location</Th>
          <Th>Status</Th>
          <Th>Added</Th>
          <Th><span className="sr-only">Actions</span></Th>
        </tr>
      </thead>
      <tbody>
        {sorted.map((job) => (
          <tr key={job.job_id}>
            <Td><ScoreMeter score={job.score_5} /></Td>
            <Td><Link className="font-medium hover:underline" to={`/jobs/${job.job_id}`}>{jobTitle(job)}</Link></Td>
            <Td>{job.location}</Td>
            <Td><StatusPill status={job.status} /></Td>
            <Td className="tabular">{formatDate(job.created_at)}</Td>
            <Td><MoveMenu job={job} onMove={onMove} /></Td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}
