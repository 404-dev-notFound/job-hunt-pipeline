import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type * as T from "@/api/generated/types";
import { keys, waitForTask } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input, Label, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/misc";
import { Checkbox } from "@/components/ui/switch";
import { friendlyError } from "@/lib/friendly-error";
import { useProfile, useSaveProfile, useTemplates, wizardError } from "../api";
import { useWizard } from "../controller";
import { asBlock } from "../steps";
import { StepFrame } from "../StepFrame";
import { TokenList } from "../TokenList";

const STEP = 4;
const OTHER = "other";
const PROPOSE_WAIT_MS = 120_000;
const LIMITS = { titles: 30, locations: 30, keywords: 100, languages: 20 }; // ProfileUpdate in backend/contracts/models.py
const PLACES = ["Dubai", "Abu Dhabi", "Sharjah", "Remote"];
const LANGUAGES = ["English", "Arabic", "Hindi"];
const MODES = [["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "On site"]] as const;

type Draft = Required<Pick<T.ProfileUpdate, "target_titles" | "target_locations" | "include_keywords" | "exclude_keywords" | "role_families" | "languages" | "work_modes">> &
  Pick<T.ProfileUpdate, "rubric_weights"> & { template_id: string | null; visa: string };

const draftFrom = (p: T.Profile): Draft => ({
  template_id: p.template_id ?? null, target_titles: p.target_titles ?? [], target_locations: p.target_locations ?? [], include_keywords: p.include_keywords ?? [],
  exclude_keywords: p.exclude_keywords ?? [], role_families: p.role_families ?? [], languages: p.languages ?? [], work_modes: p.work_modes ?? [], visa: p.visa ?? "",
  rubric_weights: p.rubric_weights ?? null,
});

const strings = (value: unknown): string[] => (Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : []);

/** The AI's proposal for "Other" (ProposedTemplate): shown for editing, saved only when the user continues. */
function proposalDraft(proposal: Record<string, unknown>): Partial<Draft> {
  const weights = Array.isArray(proposal.rubric_weights) ? proposal.rubric_weights.map(asBlock) : [];
  const pairs = weights.flatMap((w) => (typeof w.key === "string" && typeof w.value === "number" ? [[w.key, w.value] as const] : []));
  return {
    target_titles: strings(proposal.target_titles), include_keywords: strings(proposal.include_keywords), exclude_keywords: strings(proposal.exclude_keywords),
    role_families: strings(proposal.role_families), rubric_weights: pairs.length ? Object.fromEntries(pairs) : null,
  };
}

function HuntForm({ profile, templates }: { profile: T.Profile; templates: T.JobTypeTemplate[] }) {
  const { state, block, save, finish, setError, saving, editing } = useWizard();
  const saveProfile = useSaveProfile();
  const client = useQueryClient();
  const hunt = block("hunt");
  const [draft, setDraft] = useState<Draft>(() => draftFrom(profile));
  const [description, setDescription] = useState(typeof hunt.other_description === "string" ? hunt.other_description : "");
  const [proposing, setProposing] = useState(false);
  const [proposed, setProposed] = useState(hunt.proposal_confirmed === true);
  const update = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }));
  const isOther = draft.template_id === OTHER;

  const pick = (template: T.JobTypeTemplate) =>
    update({
      template_id: template.id, target_titles: template.target_titles, include_keywords: template.include_keywords, exclude_keywords: template.exclude_keywords,
      role_families: template.role_families, rubric_weights: template.rubric_weights ?? null,
    });

  const propose = async () => {
    const huntBlock = { template_id: OTHER, other_description: description.trim(), proposal_confirmed: false };
    setProposing(true);
    setProposed(false);
    try {
      const next = await save({ blocks: { hunt: huntBlock }, reopen: [STEP], step: STEP });
      if (!next) return;
      const taskId = asBlock(asBlock(next.data).tasks).propose_template;
      if (typeof taskId !== "number") return setError("The AI could not be asked. Try again.");
      const task = await waitForTask(taskId, undefined, PROPOSE_WAIT_MS);
      if (task.status === "failed") return setError("The AI could not suggest anything. Try again, or change the description.");
      await client.refetchQueries({ queryKey: keys.wizard });
      const fresh = client.getQueryData<T.WizardState>(keys.wizard);
      update(proposalDraft(asBlock(asBlock(fresh?.data).proposal)));
      setProposed(true);
    } catch (e) {
      setError(friendlyError(e));
    } finally {
      setProposing(false);
    }
  };

  const submit = async () => {
    setError(null);
    const { version: _version, base_cv_document_id: _document, ...rest } = profile;
    try {
      // The API accepts this step only after the profile for the same job type is saved.
      await saveProfile.mutateAsync({ ...rest, ...draft, visa: draft.visa.trim() || null });
    } catch (e) {
      return setError(wizardError(e));
    }
    await finish(STEP, { hunt: { template_id: draft.template_id, other_description: isOther ? description.trim() : null, proposal_confirmed: isOther } });
  };

  const missing = !draft.template_id ? "Choose a job type." : isOther && !proposed ? "Ask for suggestions first, then check them." : !draft.target_titles.length ? "Add at least one job title." : !draft.target_locations.length ? "Add at least one location." : !draft.languages.length ? "Add at least one language you speak." : null;
  const hasProposal = Boolean(state.data?.proposal) && proposed;

  return (
    <StepFrame
      number={STEP}
      intro={editing
        ? "Change which jobs the app looks for. Picking another type replaces the lists below. The next run also checks the postings it found earlier against your new choices."
        : "Tell the app which jobs to look for. Pick a type to start with a sensible list, then change anything you like."}
      primary={{ label: "Continue", disabled: missing !== null || proposing || saveProfile.isPending, onClick: () => void submit() }}
      hint={missing}
    >
      <fieldset>
        <legend className="mb-2 text-sm font-medium">Job type</legend>
        <div className="grid gap-3 sm:grid-cols-2">
          {templates.map((template) => (
            <div key={template.id} className="flex items-start gap-3">
              <input type="radio" name="template" id={`template-${template.id}`} className="mt-1 size-4 shrink-0 accent-accent" checked={draft.template_id === template.id} onChange={() => pick(template)} aria-describedby={`template-${template.id}-note`} />
              <div>
                <Label htmlFor={`template-${template.id}`}>{template.name}</Label>
                <p id={`template-${template.id}-note`} className="text-meta text-text-muted">{template.description}</p>
              </div>
            </div>
          ))}
        </div>
      </fieldset>
      {isOther ? (
        <div className="flex flex-col gap-3">
          <Field id="other-description" label="Describe the jobs you want" hint="A few sentences, up to 1000 characters. Your AI provider sees this text.">
            <Textarea id="other-description" maxLength={1000} value={description} aria-describedby="other-description-hint" onChange={(e) => setDescription(e.target.value)} />
          </Field>
          <div><Button variant="secondary" disabled={!description.trim() || proposing || saving} onClick={() => void propose()}>{proposing ? "Asking the AI" : "Suggest titles and keywords"}</Button></div>
          {hasProposal ? <p role="status">These are suggestions. Check and edit the lists below; they are saved only when you continue.</p> : null}
        </div>
      ) : null}
      <TokenList id="titles" label="Job titles" hint="Press Enter after each title." items={draft.target_titles} max={LIMITS.titles} onChange={(target_titles) => update({ target_titles })} />
      <TokenList id="locations" label="Locations" hint="Cities or countries, or Remote." items={draft.target_locations} max={LIMITS.locations} suggestions={PLACES} onChange={(target_locations) => update({ target_locations })} />
      <fieldset>
        <legend className="mb-2 text-sm font-medium">Ways of working (none means any)</legend>
        <div className="flex flex-wrap gap-6">
          {MODES.map(([mode, label]) => (
            <div key={mode} className="flex items-center gap-2">
              <Checkbox id={`mode-${mode}`} checked={draft.work_modes.includes(mode)} onCheckedChange={(on) => update({ work_modes: on === true ? [...draft.work_modes, mode] : draft.work_modes.filter((m) => m !== mode) })} />
              <Label htmlFor={`mode-${mode}`}>{label}</Label>
            </div>
          ))}
        </div>
      </fieldset>
      <Field id="visa" label="Work permit or visa (only if you need sponsorship)" hint="For example: needs a sponsored work permit in the UAE. If you fill this in, jobs that do not mention sponsorship wait for your decision and are not prepared automatically. Leave it empty if you can already work there.">
        <Input id="visa" maxLength={200} value={draft.visa} aria-describedby="visa-hint" onChange={(e) => update({ visa: e.target.value })} />
      </Field>
      <TokenList id="languages" label="Languages" hint="With your level, for example English (C1). Without this the app cannot check language requirements and prepares nothing by itself." items={draft.languages} max={LIMITS.languages} suggestions={LANGUAGES} onChange={(languages) => update({ languages })} />
      <TokenList id="include" label="Keywords to look for" hint="Words that good postings contain." items={draft.include_keywords} max={LIMITS.keywords} onChange={(include_keywords) => update({ include_keywords })} />
      <TokenList id="exclude" label="Keywords to avoid" hint="Postings with these words are ranked down or skipped." items={draft.exclude_keywords} max={LIMITS.keywords} onChange={(exclude_keywords) => update({ exclude_keywords })} />
    </StepFrame>
  );
}

export function HuntStep() {
  const profile = useProfile();
  const templates = useTemplates();
  if (profile.isError || templates.isError) return <p role="alert" className="text-danger">{friendlyError(profile.error ?? templates.error)}</p>;
  if (!profile.data || !templates.data) return <div role="status" aria-label="Loading"><Skeleton className="h-64 w-full" /></div>;
  return <HuntForm profile={profile.data} templates={templates.data} />;
}
