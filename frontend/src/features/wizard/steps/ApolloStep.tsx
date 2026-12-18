import { useState } from "react";
import { call } from "@/api/client";
import { usePutSecret, useSecrets, waitForTask } from "@/api/hooks";
import { SecretField } from "@/components/app/SecretField";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { useAnnouncer } from "@/lib/announcer";
import { describeError } from "../api";
import { useWizard } from "../controller";
import { StepFrame } from "../StepFrame";

export function ApolloStep() {
  const { block, commit } = useWizard();
  const saved = block("apollo");
  const secrets = useSecrets();
  const putSecret = usePutSecret();
  const { toast } = useAnnouncer();
  const [perRun, setPerRun] = useState(Number(saved.credits_per_run ?? 4));
  const [perCompany, setPerCompany] = useState(Number(saved.max_per_company ?? 2));
  const [testing, setTesting] = useState(false);
  const info = secrets.data?.find((s) => s.name === "apollo");

  const test = async () => {
    setTesting(true);
    try {
      const task = await waitForTask((await call("post_api_wizard_test_apollo")).task_id);
      toast(task.status === "succeeded" ? "The Apollo key test finished." : "The Apollo key test failed.", task.status === "succeeded" ? "success" : "error");
    } catch (e) {
      toast(describeError(e), "error");
    } finally {
      setTesting(false);
    }
  };

  return (
    <StepFrame
      number={2}
      intro="Apollo can find a recruiter or hiring manager contact for the jobs you prepare. This is optional and off unless you add a key."
      skip={() => void commit(2, "apollo", { skipped: true })}
      skipLabel="Skip Apollo"
      primary={{ label: "Save and continue", disabled: !info?.last4, onClick: () => void commit(2, "apollo", { skipped: false, credits_per_run: perRun, max_per_company: perCompany }) }}
    >
      <p className="text-text-secondary">Credits are never used automatically: contacts are looked up only for jobs that pass your score threshold, and never more than the limits below.</p>
      <SecretField
        id="apollo-key"
        label="Apollo API key"
        info={info}
        onSave={(value) => putSecret.mutateAsync({ name: "apollo", value }).then(() => toast("Key saved.", "success"), (e: Error) => toast(e.message, "error"))}
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id="apollo-run" label="Most credits per run" hint="Between 0 and 10">
          <Input id="apollo-run" type="number" min={0} max={10} value={perRun} onChange={(e) => setPerRun(Number(e.target.value))} aria-describedby="apollo-run-hint" />
        </Field>
        <Field id="apollo-company" label="Most contacts per company" hint="Between 0 and 2">
          <Input id="apollo-company" type="number" min={0} max={2} value={perCompany} onChange={(e) => setPerCompany(Number(e.target.value))} aria-describedby="apollo-company-hint" />
        </Field>
      </div>
      <div>
        <Button variant="secondary" onClick={() => void test()} disabled={!info?.last4 || testing}>{testing ? "Testing" : "Test key"}</Button>
      </div>
    </StepFrame>
  );
}
