import { useState } from "react";
import { call } from "@/api/client";
import { usePutSecret, useSecrets, waitForTask } from "@/api/hooks";
import { SecretField } from "@/components/app/SecretField";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { taskResult } from "../api";
import { useWizard } from "../controller";
import { StepFrame } from "../StepFrame";

const STEP = 2;
const TEST_WAIT_MS = 60_000;
const MAX_PER_RUN = 10;
const MAX_PER_COMPANY = 2;
const inRange = (text: string, max: number): boolean => /^\d{1,2}$/.test(text) && Number(text) <= max;

export function ApolloStep() {
  const { block, finish, settings } = useWizard();
  const saved = block("apollo");
  const secrets = useSecrets();
  const putSecret = usePutSecret();
  const { toast } = useAnnouncer();
  const [perRun, setPerRun] = useState(String(saved.credits_per_run ?? 4));
  const [perCompany, setPerCompany] = useState(String(saved.max_per_company ?? MAX_PER_COMPANY));
  const [testing, setTesting] = useState(false);
  const info = secrets.data?.find((s) => s.name === "apollo");
  const hasKey = Boolean(info?.last4);
  const valid = inRange(perRun, MAX_PER_RUN) && inRange(perCompany, MAX_PER_COMPANY);

  const test = async () => {
    setTesting(true);
    try {
      const task = await waitForTask((await call("post_api_wizard_test_apollo")).task_id, undefined, TEST_WAIT_MS);
      const ok = task.status === "succeeded" && taskResult(task).status === "ok";
      toast(ok ? "The Apollo key works." : "The Apollo key test failed. Check the key.", ok ? "success" : "error");
    } catch (e) {
      toast(friendlyError(e), "error");
    } finally {
      setTesting(false);
    }
  };

  return (
    <StepFrame
      number={STEP}
      intro="Optional. Apollo is a paid service that can find a recruiter or hiring manager for a job you prepared. Most people skip this."
      skip={{ label: "Skip Apollo", editLabel: settings.apollo?.enabled ? "Turn Apollo off" : undefined, onClick: () => void finish(STEP, { apollo: { skipped: true } }) }}
      primary={{ label: "Save and continue", disabled: !hasKey || !valid, onClick: () => void finish(STEP, { apollo: { skipped: false, credits_per_run: Number(perRun), max_per_company: Number(perCompany) } }) }}
      hint={hasKey ? null : "Save a key to use Apollo, or skip."}
    >
      <p className="text-text-secondary">
        {settings.apollo?.enabled ? "Apollo is on." : "Apollo is off."} Credits are spent only when you ask for a contact, and never above the limits here.
      </p>
      <SecretField
        id="apollo-key"
        label="Apollo API key"
        info={info}
        onSave={(value) => putSecret.mutateAsync({ name: "apollo", value }).then(() => toast("Key saved.", "success"), (e: unknown) => toast(friendlyError(e), "error"))}
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id="apollo-run" label="Most credits per run" hint={`0 to ${MAX_PER_RUN}`}>
          <Input id="apollo-run" type="number" min={0} max={MAX_PER_RUN} value={perRun} aria-invalid={!inRange(perRun, MAX_PER_RUN)} aria-describedby="apollo-run-hint" onChange={(e) => setPerRun(e.target.value)} />
        </Field>
        <Field id="apollo-company" label="Most contacts per company" hint={`0 to ${MAX_PER_COMPANY}`}>
          <Input id="apollo-company" type="number" min={0} max={MAX_PER_COMPANY} value={perCompany} aria-invalid={!inRange(perCompany, MAX_PER_COMPANY)} aria-describedby="apollo-company-hint" onChange={(e) => setPerCompany(e.target.value)} />
        </Field>
      </div>
      <div><Button variant="secondary" onClick={() => void test()} disabled={!hasKey || testing}>{testing ? "Testing" : "Test key"}</Button></div>
    </StepFrame>
  );
}
