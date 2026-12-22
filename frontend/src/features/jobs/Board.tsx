import { DndContext, DragOverlay, PointerSensor, TouchSensor, useDraggable, useDroppable, useSensor, useSensors, type DragEndEvent, type DragStartEvent } from "@dnd-kit/core";
import { GripVertical, Lock } from "lucide-react";
import { LazyMotion, m } from "motion/react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router";
import type { Job } from "@/api/generated/types";
import { EmptyState, ScoreMeter, StatusPill } from "@/components/app/primitives";
import { useAnnouncer } from "@/lib/announcer";
import { ALL_STATUSES, BOARD_STATUSES, USER_STATUSES, isUserStatus, jobTitle, type JobStatus } from "@/lib/jobs";
import { cn } from "@/lib/utils";
import { MoveMenu } from "./MoveMenu";

const loadMax = () => import("@/lib/motion-features-max").then((mod) => mod.default);
const SETTLE = { type: "spring", stiffness: 420, damping: 36 } as const;

interface BoardProps {
  jobs: Job[];
  showSystem: boolean;
  mobileStatus: JobStatus;
  onMove: (job: Job, status: JobStatus) => void;
}

interface Grab {
  id: string;
  target: JobStatus;
}

function CardBody({ job, dragging = false }: { job: Job; dragging?: boolean }) {
  return (
    <div className={cn("flex flex-col gap-1", dragging && "rotate-2")}>
      <span className="font-medium">{jobTitle(job)}</span>
      <span className="text-meta text-text-secondary">{[job.location, job.work_mode].filter(Boolean).join(", ")}</span>
      <ScoreMeter score={job.score_5} />
    </div>
  );
}

function JobCard({ job, grab, onGrabKey, onGrabEnd, onMove }: { job: Job; grab: Grab | null; onGrabKey: (event: KeyboardEvent, job: Job) => void; onGrabEnd: () => void; onMove: BoardProps["onMove"] }) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({ id: job.job_id });
  const grabbed = grab?.id === job.job_id;
  const { onKeyDown: _dndKeyDown, ...pointerListeners } = (listeners ?? {}) as Record<string, unknown>;
  return (
    <m.li
      layout
      transition={SETTLE}
      className={cn("flex items-start gap-1 rounded-card border bg-surface p-2", grabbed ? "border-accent ring-2 ring-accent" : "border-border", isDragging && "opacity-40")}
    >
      <button
        ref={setNodeRef}
        type="button"
        {...attributes}
        {...pointerListeners}
        role={undefined}
        aria-roledescription="draggable card"
        aria-label={`Reorder ${jobTitle(job)}`}
        aria-pressed={grabbed}
        aria-describedby="board-help"
        data-job-handle={job.job_id}
        className="mt-0.5 inline-flex size-8 shrink-0 cursor-grab touch-none items-center justify-center rounded-control text-text-secondary hover:bg-surface-2"
        onKeyDown={(event) => onGrabKey(event, job)}
        onBlur={() => grabbed && onGrabEnd()}
      >
        <GripVertical className="size-4" aria-hidden />
      </button>
      <div className="min-w-0 flex-1">
        <Link to={`/jobs/${job.job_id}`} className="block rounded-control hover:underline">
          <CardBody job={job} />
        </Link>
        <div className="mt-1"><StatusPill status={job.status} /></div>
      </div>
      <MoveMenu job={job} onMove={onMove} />
    </m.li>
  );
}

function Column({ status, jobs, active, grab, onGrabKey, onGrabEnd, onMove, mobileVisible }: { status: JobStatus; jobs: Job[]; active: boolean; grab: Grab | null; onGrabKey: (event: KeyboardEvent, job: Job) => void; onGrabEnd: () => void; onMove: BoardProps["onMove"]; mobileVisible: boolean }) {
  const droppable = isUserStatus(status);
  const { setNodeRef, isOver } = useDroppable({ id: status, disabled: !droppable });
  return (
    <section
      ref={setNodeRef}
      aria-labelledby={`col-${status.replace(/\s/g, "-")}`}
      data-status={status}
      className={cn("w-72 shrink-0 flex-col gap-2 rounded-card bg-surface-2 p-2 md:flex", mobileVisible ? "flex w-full md:w-72" : "hidden", (isOver || active) && "outline-2 outline-accent")}
    >
      <h2 id={`col-${status.replace(/\s/g, "-")}`} className="flex items-center justify-between px-1 text-sm font-medium">
        <span>{status}</span>
        <span className="tabular text-text-muted">{jobs.length}</span>
      </h2>
      {!droppable ? (
        <p className="flex items-center gap-1 px-1 text-meta text-text-muted"><Lock className="size-3" aria-hidden />Managed by the pipeline</p>
      ) : null}
      {jobs.length === 0 ? (
        <p className="px-1 py-4 text-center text-meta text-text-muted">{droppable ? "Drag a card here or use Move to..." : "No jobs here."}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {jobs.map((job) => (
            <JobCard key={job.job_id} job={job} grab={grab} onGrabKey={onGrabKey} onGrabEnd={onGrabEnd} onMove={onMove} />
          ))}
        </ul>
      )}
    </section>
  );
}

export function Board({ jobs, showSystem, mobileStatus, onMove: onMoveProp }: BoardProps) {
  const pendingFocus = useRef<string | null>(null);
  const onMove: BoardProps["onMove"] = (job, status) => {
    pendingFocus.current = job.job_id;
    onMoveProp(job, status);
  };
  useEffect(() => {
    // Focus returns to the moved card's handle once it renders in its new column (WCAG 2.4.3).
    if (!pendingFocus.current) return;
    document.querySelector<HTMLElement>(`[data-job-handle="${pendingFocus.current}"]`)?.focus();
    pendingFocus.current = null;
  }, [jobs]);
  const { announce } = useAnnouncer();
  const [grab, setGrab] = useState<Grab | null>(null);
  const [dragging, setDragging] = useState<Job | null>(null);
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }), useSensor(TouchSensor, { activationConstraint: { delay: 150, tolerance: 6 } }));
  const statuses = useMemo(() => (showSystem ? ALL_STATUSES : BOARD_STATUSES), [showSystem]);
  const byStatus = useMemo(() => {
    const groups = new Map<JobStatus, Job[]>(statuses.map((s) => [s, []]));
    for (const job of jobs) groups.get(job.status)?.push(job);
    for (const list of groups.values()) list.sort((a, b) => (b.score_5 ?? -1) - (a.score_5 ?? -1));
    return groups;
  }, [jobs, statuses]);

  const position = (job: Job, status: JobStatus) => {
    const list = byStatus.get(status) ?? [];
    return `${list.filter((j) => j.job_id !== job.job_id).length + 1} of ${list.filter((j) => j.job_id !== job.job_id).length + 1}`;
  };

  const onGrabKey = (event: KeyboardEvent, job: Job) => {
    const label = jobTitle(job);
    if (!grab || grab.id !== job.job_id) {
      if (event.key === " " || event.key === "Enter") {
        event.preventDefault();
        setGrab({ id: job.job_id, target: job.status });
        announce(`Picked up ${label} from ${job.status}. Use left and right arrow keys to choose a column, space to drop, escape to cancel.`);
      }
      return;
    }
    const order = statuses.filter((s) => USER_STATUSES.includes(s) || s === job.status);
    const index = order.indexOf(grab.target);
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      const next = order[(index + (event.key === "ArrowRight" ? 1 : -1) + order.length) % order.length]!;
      setGrab({ id: job.job_id, target: next });
      announce(`${label} is over ${next}, position ${position(job, next)}.`);
    } else if (event.key === " " || event.key === "Enter") {
      event.preventDefault();
      setGrab(null);
      if (grab.target === job.status) announce(`${label} dropped. It stays in ${job.status}.`);
      else onMove(job, grab.target);
    } else if (event.key === "Escape") {
      event.preventDefault();
      setGrab(null);
      announce(`Move cancelled. ${label} stays in ${job.status}.`);
    }
  };

  const handleStart = (event: DragStartEvent) => setDragging(jobs.find((j) => j.job_id === event.active.id) ?? null);
  const handleEnd = (event: DragEndEvent) => {
    setDragging(null);
    const job = jobs.find((j) => j.job_id === event.active.id);
    const target = event.over?.id as JobStatus | undefined;
    if (job && target && target !== job.status && isUserStatus(target)) onMove(job, target);
  };

  if (jobs.length === 0) {
    return <EmptyState title="No jobs match" description="Change the filters or run a scan to find new postings." />;
  }

  return (
    <LazyMotion features={loadMax} strict>
      <p id="board-help" className="sr-only">
        Press space to pick up this card, left and right arrow keys to choose a column, space to drop and escape to cancel. You can also use the Move to menu.
      </p>
      <DndContext sensors={sensors} onDragStart={handleStart} onDragEnd={handleEnd} onDragCancel={() => setDragging(null)}>
        <div className="flex gap-3 overflow-x-auto pb-4" role="group" aria-label="Pipeline board">
          {statuses.map((status) => (
            <Column
              key={status}
              status={status}
              jobs={byStatus.get(status) ?? []}
              active={grab?.target === status}
              grab={grab}
              onGrabKey={onGrabKey}
              onGrabEnd={() => setGrab(null)}
              onMove={onMove}
              mobileVisible={status === mobileStatus}
            />
          ))}
        </div>
        <DragOverlay>
          {dragging ? (
            <div className="w-72 rounded-card border border-accent bg-surface p-3 shadow-pop">
              <CardBody job={dragging} dragging />
            </div>
          ) : null}
        </DragOverlay>
      </DndContext>
    </LazyMotion>
  );
}
