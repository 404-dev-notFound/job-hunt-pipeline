import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call } from "@/api/client";
import type { SecretInfo } from "@/api/generated/types";
import { keys, usePutSecret, useSecrets, waitForTask } from "@/api/hooks";
import { SecretField } from "@/components/app/SecretField";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/input";
import { Badge } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { useAnnouncer } from "@/lib/announcer";
import { BRIDGE_WARNING, KEY_LABEL, SECRET_FOR, STATUS_TEXT, type Provider } from "@/lib/ai-providers";
import { friendlyError } from "@/lib/friendly-error";
import { taskResult, type BlockInput } from "../api";
import { CapsFields, capsText, parseCaps, useCapsDraft } from "../CapsFields";
import { compatibleBase, CompatibleFields } from "@/features/settings/CompatibleFields";
import { useWizard } from "../controller";
import { asBlock } from "../steps";
import { StepFrame } from "../StepFrame";

const STEP = 1;
const TEST_WAIT_MS = 300_000;
const MAIN_PROVIDERS: ReadonlyArray<{ id: Provider; name: string; note: string }> = [
  { id: "anthropic", name: "Anthropic (recommended)", note: "Needs an API key from the Anthropic console. You pay for what you use." },
  { id: "openai_compatible", name: "OpenAI-compatible", note: "Use OpenRouter, OpenAI, Groq, Together, LM Studio or vLLM." },
  { id: "gemini", name: "Google Gemini", note: "Needs an API key from Google AI Studio." },
  { id: "ollama", name: "Ollama (local model)", note: "Free and stays on this computer, but it only does the first quick screening. Reading your CV, full scoring and drafts need a provider that supports those tasks." },
];

function ProviderOption({ id, name, note, checked, onSelect }: { id: Provider; name: string; note: string; checked: boolean; onSelect: () => void }) {
  return (
    <div className="flex items-start gap-3">
      <input type="radio" id={`provider-${id}`} name="provider" className="mt-1 size-4 shrink-0 accent-accent" checked={checked} onChange={onSelect} aria-describedby={`provider-${id}-note`} />
      <div>
        <Label htmlFor={`provider-${id}`}>{name}</Label>
        <p id={`provider-${id}-note`} className="text-text-secondary">{note}</p>
      </div>
    </div>
  );
}

type TestState = { kind: "idle" } | { kind: "running" } | { kind: "passed"; note: string } | { kind: "failed"; note: string };

/** The one full evaluation of the test (GateResult.evaluate in backend/jhp/llm/keytest.py). */
const EVALUATE_NOTE: Record<string, string> = {
  ok: " One full evaluation also worked.",
  failed: " But scoring jobs did not work with this provider. Your key is fine: update the app, or choose another provider.",
  busy: " The provider was too busy to try a full evaluation. Test again later to be sure.",
  skipped: " The full evaluation was not tried, because of your spend limit.",
};

function GeminiPrivacy() {
  return (
    <p data-testid="gemini-privacy" className="rounded-card border border-border p-3">
      Free Google AI Studio keys: Google may use what the app sends (your CV and job texts) to improve its products. A key from a project with
      billing enabled does not have this. For your CV, prefer a billing-enabled key. docs/gemini.md has the link to Google&apos;s own page.
    </p>
  );
}

/** What a finished key test means. Only fixed texts are shown, never the provider's own message. */
function readTest(result: Record<string, unknown>, succeeded: boolean): TestState {
  if (!succeeded || result.ok !== true) {
    const gate = asBlock(result.gate);
    if (gate.evaluate === "failed" || gate.passed === 0) {
      return { kind: "failed", note: "The connection answered, but the model did not pass the structured JSON check. Check your limits or try a different model." };
    }
    const reason = typeof result.status === "string" ? STATUS_TEXT[result.status] : undefined;
    return { kind: "failed", note: reason ? `Test failed: ${reason}.` : "Test failed. Check the key and your provider account, then try again." };
  }
  const gate = asBlock(result.gate);
  const sample = typeof gate.passed === "number" && typeof gate.total === "number" ? ` ${gate.passed} of ${gate.total} sample postings were read correctly.` : "";
  const daily = asBlock(result.daily);
  const day = typeof daily.jobs === "number" && typeof daily.better_cvs === "number"
    ? ` Google's daily limits are enough for about ${daily.jobs} prepared jobs a day; the larger model can write about ${daily.better_cvs} of the CVs. To raise the limits, see docs/gemini.md.`
    : "";
  return { kind: "passed", note: `Test passed.${sample}${typeof gate.evaluate === "string" ? (EVALUATE_NOTE[gate.evaluate] ?? "") : ""}${day}` };
}

export function AiStep() {
  const { settings, save, finish, saving, editing } = useWizard();
  const ai = settings.ai ?? {};
  const client = useQueryClient();
  const secrets = useSecrets();
  const putSecret = usePutSecret();
  const { toast, announce } = useAnnouncer();
  const [provider, setProvider] = useState<Provider>(ai.provider ?? "anthropic");
  const [baseUrl, setBaseUrl] = useState(ai.compatible_base_url ?? "");
  const [model, setModel] = useState(ai.compatible_model ?? "");
  const compatible = provider === "openai_compatible";
  const [opus, setOpus] = useState(ai.quality_opus ?? false);
  // What the last save sent: the switch is sent only when it differs from this, so another tab's choice is not turned back.
  const [opusSaved, setOpusSaved] = useState(opus);
  const { draft: caps, setDraft: setCaps, edited: editedCaps, markSaved } = useCapsDraft(ai.caps ?? {});
  const [test, setTest] = useState<TestState>({ kind: "idle" });

  const secretName = SECRET_FOR[provider];
  const info = secrets.data?.find((s: SecretInfo) => s.name === secretName);
  const hasKey = compatible ? Boolean(baseUrl.trim() && model.trim()) : secretName === null || Boolean(info?.last4);
  const parsedCaps = parseCaps(caps, ai.caps ?? {});
  // Built from the live settings at the moment of saving: a limit changed in Settings or another tab is kept unless it was edited here.
  const edited = editedCaps();
  const block: Record<string, BlockInput> = { ai: ({ settings: live }) => ({ provider, models: live.ai?.models ?? {}, compatible_base_url: compatible ? baseUrl.trim() : live.ai?.compatible_base_url, compatible_model: compatible ? model.trim() : live.ai?.compatible_model, quality_opus: opus === opusSaved ? live.ai?.quality_opus : opus, caps: { ...live.ai?.caps, ...edited } }) };
  // A replaced key goes back to "untested" on its own record, so both must be fine.
  const working = ai.provider === provider && ai.status === "ok"
    && (secretName === null || info?.status === "ok" || (compatible && !info))
    && (!compatible || (ai.compatible_base_url === compatibleBase(baseUrl) && ai.compatible_model === model.trim()));
  const running = test.kind === "running";

  const runTest = async () => {
    setTest({ kind: "running" });
    // The test uses the saved provider and limits, so save them first; the step is open again until the test passes.
    if (!(await save({ blocks: block, reopen: [STEP], step: STEP }))) {
      setTest({ kind: "idle" });
      return;
    }
    markSaved(caps);
    setOpusSaved(opus);
    let outcome: TestState;
    try {
      const { task_id } = await call("post_api_wizard_test_ai");
      const task = await waitForTask(task_id, undefined, TEST_WAIT_MS);
      outcome = readTest(taskResult(task), task.status === "succeeded");
    } catch (e) {
      outcome = { kind: "failed", note: friendlyError(e) };
    }
    // The worker wrote the result to the settings and to the key record.
    await Promise.all([client.refetchQueries({ queryKey: keys.settings }), client.refetchQueries({ queryKey: keys.secrets })]);
    setTest(outcome);
    if (outcome.kind !== "idle" && outcome.kind !== "running") announce(outcome.note);
  };
  const updateCompatible = (setter: (value: string) => void) => (value: string) => {
    setter(value);
    setTest({ kind: "idle" });
  };
  const choose = (next: Provider) => {
    setProvider(next);
    setTest({ kind: "idle" });
  };

  return (
    <StepFrame
      number={STEP}
      intro="The app uses an AI model to read your CV, score postings and draft documents. It runs on your own account, so you control the cost."
      primary={{ label: "Continue", disabled: !working || running || !parsedCaps, onClick: () => void finish(STEP, block) }}
      hint={working ? null : editing ? "You can save after a successful test." : "Continue opens after a successful test."}
    >
      <fieldset className="flex flex-col gap-4" disabled={running}>
        <legend className="mb-2 text-sm font-medium">Which AI should the app use?</legend>
        {MAIN_PROVIDERS.map((p) => <ProviderOption key={p.id} {...p} checked={provider === p.id} onSelect={() => choose(p.id)} />)}
        <details className="rounded-card border border-border p-3" open={provider === "claude_cli" || undefined}>
          <summary className="cursor-pointer text-sm font-medium">Advanced: experimental option</summary>
          <div className="mt-3"><ProviderOption id="claude_cli" name="Claude subscription (experimental bridge)" note={BRIDGE_WARNING} checked={provider === "claude_cli"} onSelect={() => choose("claude_cli")} /></div>
        </details>
      </fieldset>
      {compatible ? <CompatibleFields baseUrl={baseUrl} model={model}
        onBaseUrl={updateCompatible(setBaseUrl)} onModel={updateCompatible(setModel)} /> : null}
      {provider === "gemini" ? <GeminiPrivacy /> : null}
      <p className="font-medium">A Claude subscription is not an API key.</p>
      {secretName ? (
        <SecretField
          key={secretName}
          id="ai-key"
          label={KEY_LABEL[provider]}
          info={info}
          onSave={(value) =>
            putSecret.mutateAsync({ name: secretName, value, ...(compatible ? { compatible_base_url: baseUrl.trim() } : {}) }).then(
              () => {
                setTest({ kind: "idle" });
                toast("Key saved. Now test it.", "success");
              },
              (e: unknown) => toast(friendlyError(e), "error"),
            )
          }
        />
      ) : (
        <p className="text-text-secondary">Ollama needs no key. Make sure it is running on this computer.</p>
      )}
      <p className="text-meta text-text-muted">The key is stored encrypted on this computer. Never paste a password here.</p>
      {provider === "anthropic" ? (
        <div className="flex items-center gap-3">
          <Switch id="opus" checked={opus} onCheckedChange={setOpus} />
          <Label htmlFor="opus">Use the strongest model for CV writing (costs more)</Label>
        </div>
      ) : null}
      <CapsFields draft={caps} onChange={setCaps} />
      {provider === "claude_cli" ? <p className="text-text-secondary">The bridge uses your plan, not money: these limits do not apply to it. It stops after 200 calls a day.</p> : null}
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="secondary" onClick={() => void runTest()} disabled={running || saving || !hasKey || !parsedCaps}>{running ? "Testing" : provider === "ollama" || provider === "claude_cli" || compatible ? "Test connection" : "Test key"}</Button>
          <Badge tone={working ? "success" : "neutral"}>{working ? STATUS_TEXT.ok : STATUS_TEXT.untested}</Badge>
        </div>
        <p className="text-meta text-text-muted">The test makes a few small calls.</p>
        {test.kind === "passed" || test.kind === "failed" ? (
          <p data-testid="test-result" className={test.kind === "passed" ? "text-success" : "text-danger"}>
            {test.note}{test.kind === "passed" ? ` Your limits: ${capsText(ai.caps ?? {})}.` : ""}
          </p>
        ) : null}
      </div>
    </StepFrame>
  );
}
