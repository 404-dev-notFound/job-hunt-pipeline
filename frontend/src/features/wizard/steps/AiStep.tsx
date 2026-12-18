import { useState } from "react";
import { call } from "@/api/client";
import type * as T from "@/api/generated/types";
import { usePutSecret, useSecrets, useSettings, waitForTask } from "@/api/hooks";
import { SecretField } from "@/components/app/SecretField";
import { Button } from "@/components/ui/button";
import { Field, Input, Label } from "@/components/ui/input";
import { Badge } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { useAnnouncer } from "@/lib/announcer";
import { describeError } from "../api";
import { useWizard } from "../controller";
import { StepFrame } from "../StepFrame";

type Provider = "anthropic" | "gemini" | "ollama";
const SECRET_FOR: Record<Provider, T.SecretInfo["name"] | null> = { anthropic: "ai:anthropic", gemini: "ai:gemini", ollama: null };
const PROVIDERS: Array<{ id: Provider; name: string; note: string }> = [
  { id: "anthropic", name: "Claude (recommended)", note: "Needs an API key. A Claude Pro or Max chat subscription does not include one: the API is billed separately, pay as you go." },
  { id: "gemini", name: "Google Gemini", note: "Has a free tier. On the free tier Google may use your prompts, which includes your CV text, to improve its products." },
  { id: "ollama", name: "Local model (Ollama)", note: "Free and private, lower accuracy. Used for screening only." },
];
const STATUS_TEXT: Record<string, string> = {
  untested: "Not tested yet", ok: "Working", invalid_key: "The provider rejected the key", no_credit: "The account has no credit",
  rate_limited: "Rate limited, try again later", org_not_allowed: "Your organisation does not allow this key", network: "Could not reach the provider",
};
const CAPS = [["usd_per_run", "Per run (USD)"], ["usd_per_day", "Per day (USD)"], ["usd_per_month", "Per month (USD)"]] as const;

export function AiStep() {
  const { commit, saving } = useWizard();
  const settings = useSettings();
  const secrets = useSecrets();
  const putSecret = usePutSecret();
  const { toast } = useAnnouncer();
  const ai = settings.data?.ai;
  const [provider, setProvider] = useState<Provider | null>(null);
  const [opus, setOpus] = useState<boolean | null>(null);
  const [caps, setCaps] = useState<Record<string, number>>({});
  const [testing, setTesting] = useState(false);
  const chosen = provider ?? ((ai?.provider as Provider | undefined) ?? "anthropic");
  const secretName = SECRET_FOR[chosen];
  const info = secrets.data?.find((s) => s.name === secretName);
  const block = () => ({
    provider: chosen,
    models: ai?.models ?? {},
    quality_opus: opus ?? ai?.quality_opus ?? false,
    caps: { ...(ai?.caps ?? {}), ...caps },
  });
  const status = ai && ai.provider === chosen ? (ai.status ?? "untested") : "untested";

  const test = async () => {
    setTesting(true);
    try {
      if (!(await commit(1, "ai", block(), { stay: true, complete: false }))) return;
      const ref = await call("post_api_wizard_test_ai");
      const task = await waitForTask(ref.task_id);
      await settings.refetch();
      toast(task.status === "succeeded" ? "The key test finished." : "The key test failed. Check the key and your provider account.", task.status === "succeeded" ? "success" : "error");
    } catch (e) {
      toast(describeError(e), "error");
    } finally {
      setTesting(false);
    }
  };

  return (
    <StepFrame
      number={1}
      intro="The app uses an AI model to screen postings, score them and draft your CV changes. It runs on your own account, so you control the cost."
      primary={{ label: "Continue", disabled: status !== "ok" || testing, onClick: () => void commit(1, "ai", block()) }}
    >
      <fieldset className="flex flex-col gap-3">
        <legend className="mb-1 text-sm font-medium">Which AI provider do you want to use?</legend>
        {PROVIDERS.map((p) => (
          <div key={p.id} className="flex items-start gap-3">
            <input type="radio" id={`provider-${p.id}`} name="provider" className="mt-1" checked={chosen === p.id} onChange={() => setProvider(p.id)} aria-describedby={`provider-${p.id}-note`} />
            <div>
              <Label htmlFor={`provider-${p.id}`}>{p.name}</Label>
              <p id={`provider-${p.id}-note`} className="text-meta text-text-muted">{p.note}</p>
            </div>
          </div>
        ))}
      </fieldset>
      {chosen === "anthropic" ? (
        <ol className="list-decimal pl-5 text-text-secondary" aria-label="How to get a Claude API key">
          <li>Open platform.claude.com and sign in.</li>
          <li>Under Billing, buy credits (USD 10 to 20 is plenty to start) and leave auto-reload off.</li>
          <li>Under Spending, set a monthly spend limit.</li>
          <li>Create an API key, name it after this app and copy it once.</li>
          <li>Paste it below and press Test key.</li>
        </ol>
      ) : null}
      {secretName ? (
        <SecretField
          id="ai-key"
          label={`${chosen === "anthropic" ? "Anthropic" : "Gemini"} API key`}
          info={info}
          onSave={(value) => putSecret.mutateAsync({ name: secretName, value }).then(() => toast("Key saved.", "success"), (e: Error) => toast(e.message, "error"))}
        />
      ) : (
        <p className="text-text-secondary">Ollama needs no key. Make sure it is running on this computer.</p>
      )}
      <p className="text-meta text-text-muted">We never ask for your Claude login and never will. Do not paste your password or session tokens here.</p>
      <div className="flex items-center gap-3">
        <Switch id="opus" checked={opus ?? ai?.quality_opus ?? false} onCheckedChange={setOpus} />
        <Label htmlFor="opus">Higher quality CV writing (about twice the cost)</Label>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        {CAPS.map(([key, label]) => (
          <Field key={key} id={key} label={label} hint="An estimate-based limit">
            <Input id={key} type="number" min={0} step={0.5} aria-describedby={`${key}-hint`} defaultValue={ai?.caps?.[key] ?? 0} onChange={(e) => setCaps((c) => ({ ...c, [key]: Number(e.target.value) }))} />
          </Field>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="secondary" onClick={() => void test()} disabled={testing || saving || (Boolean(secretName) && !info?.last4)}>
          {testing ? "Testing" : "Test key"}
        </Button>
        <Badge tone={status === "ok" ? "success" : status === "untested" ? "neutral" : "danger"}>{STATUS_TEXT[status]}</Badge>
      </div>
    </StepFrame>
  );
}
