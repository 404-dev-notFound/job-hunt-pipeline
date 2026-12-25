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
/** The contact fact the name goes into: one the user confirmed. A removed one is never brought back from here. */
const confirmedContact = (facts: readonly FactCard[]): FactCard | undefined => facts.find((f) => f.kind === "contact" && f.status === "confirmed");

/**
 * True when a PDF or Word CV cannot get its editable template: the API builds it (bootstrap_base_tex in backend/jhp/cv/bootstrap.py)
 * from confirmed facts, and only when a confirmed contact fact has a name. Without it jobs are prepared with the flag no_base_cv.
 */
export function needsTemplateName(base: BaseCvInfo | undefined, facts: readonly FactCard[]): boolean {
  if (base?.kind !== "cv_upload" || facts.length === 0 || facts.some((f) => f.status === "unverified")) return false;
  return !facts.some((f) => f.kind === "contact" && f.status === "confirmed" && hasName(f));
}

/** Tells the user why no editable CV template exists and lets them add their name to their confirmed contact fact. */
export function NoTemplateNotice({ facts }: { facts: readonly FactCard[] }) {
  const client = useQueryClient();
  const patch = usePatchFact();
  const { announce, toast } = useAnnouncer();
  const contact = confirmedContact(facts);
  const removed = facts.some((f) => f.kind === "contact" && f.status === "rejected");
  const [name, setName] = useState("");
  const trimmed = name.trim();
  const valid = trimmed !== "" && trimmed.length <= MAX_NAME;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!contact || !valid) return;
    try {
      // Read the fact again: another tab may have removed or changed it since this screen loaded.
      const live = confirmedContact(await call("get_api_facts"));
      if (!live) {
        await client.invalidateQueries({ queryKey: keys.facts });
        toast("Your contact details changed in another window, so nothing was saved.", "error");
        return;
      }
      // The fact was confirmed already and only the name is added. The API builds the template when no fact is left to check.
      await patch.mutateAsync({ id: live.id ?? 0, patch: { data: { ...live.data, name: trimmed }, status: "confirmed" } });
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
        <p className="text-text-secondary">
          {removed ? "You removed the contact details the AI found, so they are not used. If they were right, open “Facts you have checked” above and choose Check again on them, then confirm them. " : "The AI found no contact details in this CV. "}
          Or upload your CV as a LaTeX (.tex) file, which needs no template, or add your name and email at the top of your CV and upload it again.
        </p>
      )}
    </Card>
  );
}
