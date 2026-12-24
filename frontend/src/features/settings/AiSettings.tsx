import { useState } from "react";
import { call } from "@/api/client";
import type { SecretInfo } from "@/api/generated/types";
import { useDeleteSecret, usePutSecret, useSaveSettings, useSecrets, useSettings, useUsage, waitForTask } from "@/api/hooks";
import { SecretField } from "@/components/app/SecretField";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Badge, Card } from "@/components/ui/misc";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useAnnouncer } from "@/lib/announcer";
import { formatUsd } from "@/lib/jobs";

type Provider = "anthropic" | "gemini" | "ollama" | "claude_cli";
const SECRET_FOR: Record<Provider, SecretInfo["name"] | null> = { anthropic: "ai:anthropic", gemini: "ai:gemini", ollama: null, claude_cli: "claude_bridge_token" };
const KEY_LABEL: Record<Provider, string> = { anthropic: "Anthropic API key", gemini: "Gemini API key", ollama: "", claude_cli: "Bridge token" };
const STATUS_TEXT: Record<string, string> = {
  untested: "Not tested yet", ok: "Working", invalid_key: "The provider rejected the key", no_credit: "The account has no credit",
  rate_limited: "Rate limited, try later", org_not_allowed: "Your organisation does not allow this key", network: "Could not reach the provider",
};

export function AiSettings() {
  const settings = useSettings();
  const secrets = useSecrets();
  const usage = useUsage();
  const save = useSaveSettings();
  const putSecret = usePutSecret();
  const delSecret = useDeleteSecret();
  const { toast } = useAnnouncer();
  const [testing, setTesting] = useState(false);
  const ai = settings.data?.ai;
  const provider = (ai?.provider ?? "anthropic") as Provider;
  const secretName = SECRET_FOR[provider];
  const info = secrets.data?.find((s) => s.name === secretName);

  const update = (patch: Partial<NonNullable<typeof ai>>) => {
    if (!settings.data || !ai) return;
    const { status: _status, ...rest } = ai;
    save.mutate({ ai: { ...rest, ...patch }, apollo: settings.data.apollo, sources_tiers: settings.data.sources_tiers, ui: settings.data.ui, privacy_ack_version: settings.data.privacy_ack_version }, { onError: (e) => toast(e.message, "error") });
  };

  const test = async () => {
    setTesting(true);
    try {
      const ref = await call("post_api_wizard_test_ai");
      const task = await waitForTask(ref.task_id);
      toast(task.status === "succeeded" && task.result?.ok !== false ? "The key works." : "The key test failed. Check the key and your provider account.", task.status === "succeeded" ? "success" : "error");
      void settings.refetch();
    } catch (error) {
      toast(error instanceof Error ? error.message : "The test could not run.", "error");
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <Card aria-labelledby="ai-provider">
        <h2 id="ai-provider" className="text-base font-medium">AI provider</h2>
        <p className="mt-1 text-text-secondary">Your own key is used for scoring and writing documents. It is stored encrypted on this computer.</p>
        <div className="mt-4 flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <label id="provider-label" htmlFor="provider" className="text-sm font-medium">Provider</label>
            <Select value={provider} onValueChange={(v) => update({ provider: v as Provider })}>
              <SelectTrigger id="provider" aria-labelledby="provider-label"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="anthropic">Anthropic</SelectItem>
                <SelectItem value="gemini">Gemini</SelectItem>
                <SelectItem value="ollama">Ollama (local, scoring only)</SelectItem>
                <SelectItem value="claude_cli">Claude subscription (experimental bridge)</SelectItem>
              </SelectContent>
            </Select>
          </div>
          {provider === "claude_cli" ? (
            <p role="note" className="rounded-md border border-border p-3 text-text-secondary">
              Experimental and off by default. Runs the Claude command-line tool that is logged in on this computer, through a small bridge you
              start yourself. Your plan's usage limits apply and calls are slower. Whether Anthropic allows this use is not settled; you accept that
              risk. Read docs/CLAUDE_BRIDGE.md first.
            </p>
          ) : null}
          {secretName ? (
            <SecretField
              id="ai-key"
              label={KEY_LABEL[provider]}
              info={info}
              onSave={(value) => putSecret.mutateAsync({ name: secretName, value }).then(() => toast("Key saved.", "success"), (e: Error) => toast(e.message, "error"))}
              onDelete={() => delSecret.mutateAsync(secretName).then(() => toast("Key removed.", "success"))}
            />
          ) : <p className="text-text-secondary">Ollama needs no key. It is used for the cheapest scoring step only.</p>}
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="secondary" onClick={() => void test()} disabled={testing}>{testing ? "Testing" : "Test connection"}</Button>
            {ai ? <Badge tone={ai.status === "ok" ? "success" : ai.status === "untested" ? "neutral" : "danger"}>{STATUS_TEXT[ai.status ?? "untested"]}</Badge> : null}
          </div>
        </div>
      </Card>
      <Card aria-labelledby="caps-heading">
        <h2 id="caps-heading" className="text-base font-medium">Spend limits (estimates)</h2>
        <p className="mt-1 text-text-secondary">Runs stop when a limit is reached. Amounts are estimates, your provider console is the source of truth.</p>
        {ai ? (
          <div className="mt-3 grid gap-4 sm:grid-cols-3">
            {(["usd_per_run", "usd_per_day", "usd_per_month"] as const).map((key) => (
              <Field key={key} id={key} label={key === "usd_per_run" ? "Per run (USD)" : key === "usd_per_day" ? "Per day (USD)" : "Per month (USD)"}>
                <Input id={key} type="number" min={0} step={0.5} defaultValue={ai.caps?.[key] ?? 0} onBlur={(e) => update({ caps: { ...ai.caps, [key]: Number(e.target.value) } })} />
              </Field>
            ))}
          </div>
        ) : null}
        {usage.data ? <p className="mt-3 tabular text-text-secondary">Used: {formatUsd(usage.data.today_usd)} today, {formatUsd(usage.data.month_usd)} this month (estimate).</p> : null}
      </Card>
    </div>
  );
}
