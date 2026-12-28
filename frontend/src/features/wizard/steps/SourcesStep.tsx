import { useSources } from "@/api/hooks";
import { Card, Skeleton } from "@/components/ui/misc";
import { JobBoards } from "@/features/sources/JobBoards";
import { SourceManager } from "@/features/sources/SourceManager";
import { friendlyError } from "@/lib/friendly-error";
import { tiersBlock } from "../api";
import { AddSource } from "../AddSource";
import { useWizard } from "../controller";
import { StepFrame } from "../StepFrame";

const STEP = 6;

export function SourcesStep() {
  const { block, finish } = useWizard();
  const sources = useSources();
  const all = sources.data ?? [];
  const next = () => {
    const saved = block("sources");
    // Switches on this screen are saved at once through /api/sources; the wizard only records that the step is done.
    // The tiers are the live ones at the moment of saving, so a tier switched on in Settings or another tab stays on.
    void finish(STEP, { sources: ({ settings: live }) => ({ disabled_seed_ids: saved.disabled_seed_ids ?? [], ...tiersBlock(live.sources_tiers) }) });
  };

  return (
    <StepFrame number={STEP} intro="These are the public careers pages the app checks. The list starts with employers in the UAE. Changes here are saved right away." primary={{ label: "Continue", editLabel: "Done", disabled: !sources.data, onClick: next }}>
      {sources.isError ? <p role="alert" className="text-danger">{friendlyError(sources.error)}</p> : null}
      {sources.isPending ? <div role="status" aria-label="Loading sources"><Skeleton className="h-40 w-full" /></div> : null}
      {sources.data ? (
        <>
          <Card aria-labelledby="companies-heading">
            <h3 id="companies-heading" className="mb-3 text-base font-medium">Companies</h3>
            <SourceManager sources={all} />
          </Card>
          <JobBoards sources={all} />
          <AddSource />
        </>
      ) : null}
    </StepFrame>
  );
}
