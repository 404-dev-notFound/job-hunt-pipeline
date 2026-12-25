import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { call } from "@/api/client";
import type { BaseCvInfo, FactCard } from "@/api/generated/types";
import { keys, usePatchFact } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { stripDirectionControls, valueToText } from "@/features/cv/fact-values";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";

const MAX_NAME = 200;
const hasName = (fact: FactCard): boolean => valueToText(fact.data.name).trim() !== "";

/**
 * True when a PDF or Word CV cannot get its editable template: the API builds it (bootstrap_base_tex in backend/jhp/cv/bootstrap.py)
 * from confirmed facts, and only when a confirmed contact fact has a name. Without it jobs are prepared with the flag no_base_cv.
 */
export function needsTemplateName(base: BaseCvInfo | undefined, facts: readonly FactCard[]): boolean {
  if (base?.kind !== "cv_upload" || facts.length === 0 || facts.some((f) => f.status === "unverified")) return false;
  return !facts.some((f) => f.kind === "contact" && f.status === "confirmed" && hasName(f));
}

/** Tells the user why no editable CV template exists and lets them add their name to their contact fact. */
export function NoTemplateNotice({ facts }: { facts: readonly FactCard[] }) {
  const client = useQueryClient();
  const patch = usePatchFact();
  const { announce, toast } = useAnnouncer();
  // The contact fact the name goes into: the one the AI found (a removed one too, the user may have removed it by mistake).
  const contact = facts.find((f) => f.kind === "contact" && f.status === "confirmed") ?? facts.find((f) => f.kind === "contact");
  const [name, setName] = useState(() => valueToText(contact?.data.name));
  const trimmed = name.trim();
  const valid = trimmed !== "" && trimmed.length <= MAX_NAME;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!contact || !valid) return;
    try {
      // The user typed this name themselves, so saving it also confirms the fact.
      await patch.mutateAsync({ id: contact.id ?? 0, patch: { data: { ...contact.data, name: trimmed }, status: "confirmed" } });
      // Every fact is checked, so this only builds the template: it confirms nothing the user has not looked at.
      await call("post_api_facts_confirm_all");
      await client.invalidateQueries({ queryKey: keys.baseCv });
      announce("Your name was added. The editable CV template is ready.");
    } catch (e) {
      toast(friendlyError(e), "error");
    }
  };

  return (
    <Card aria-labelledby="no-template-heading" className="flex flex-col gap-3 border-warning" role="region">
      <h3 id="no-template-heading" className="text-base font-medium">No editable CV template yet</h3>
      <p>
        The app cannot build an editable CV from this PDF or Word file, because none of your confirmed facts is a contact detail with your name.
        Until that exists, the app will find and score jobs but cannot tailor a CV for them.
      </p>
      {contact ? (
        <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3">
          <Field id="template-name" label="Your name" hint="Written at the top of your CV. You typed it, so it counts as confirmed.">
            <Input id="template-name" autoComplete="name" maxLength={MAX_NAME} value={name} aria-describedby="template-name-hint" onChange={(e) => setName(stripDirectionControls(e.target.value))} />
          </Field>
          <div><Button type="submit" disabled={!valid || patch.isPending}>Add my name</Button></div>
        </form>
      ) : (
        <p className="text-text-secondary">The AI found no contact details in this CV. Upload your CV as a LaTeX (.tex) file, which needs no template, or add your name and email at the top of your CV and upload it again.</p>
      )}
    </Card>
  );
}
