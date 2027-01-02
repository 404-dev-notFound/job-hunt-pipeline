import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call, urlFor } from "@/api/client";
import type { GmailConfig, SecretInfo } from "@/api/generated/types";
import { keys, usePutSecret, useSecrets } from "@/api/hooks";
import { SecretField } from "@/components/app/SecretField";
import { Button, buttonVariants } from "@/components/ui/button";
import { Badge } from "@/components/ui/misc";
import { useAnnouncer } from "@/lib/announcer";
import { friendlyError } from "@/lib/friendly-error";
import { useIntegration } from "../api";
import { useWizard } from "../controller";
import { StepFrame } from "../StepFrame";
import { TokenList } from "../TokenList";

const STEP = 7;
const MAX_SENDERS = 50;
const EMAIL = /^[^\s@,<>]+@[^\s@,<>]+\.[^\s@,<>]+$/;
const STATUS = { off: "Not connected", ok: "Connected", error: "Not working", needs_reconnect: "Connect again" } as const;
const CREDENTIALS = [["gmail:client_id", "Google OAuth client ID"], ["gmail:client_secret", "Google OAuth client secret"]] as const;

export function GmailStep() {
  const { finish } = useWizard();
  const client = useQueryClient();
  const gmail = useIntegration("gmail");
  const secrets = useSecrets();
  const putSecret = usePutSecret();
  const { toast } = useAnnouncer();
  const [draft, setDraft] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [sendDraft, setSendDraft] = useState<boolean | null>(null);

  const config = gmail.data?.config as GmailConfig | undefined;
  const senders = draft ?? config?.sender_allowlist ?? [];
  const sendFollowups = sendDraft ?? config?.send_followups ?? false;
  const wrong = senders.filter((s) => !EMAIL.test(s));
  const secret = (name: SecretInfo["name"]) => secrets.data?.find((s) => s.name === name);
  const hasCredentials = CREDENTIALS.every(([name]) => Boolean(secret(name)?.last4));
  const ready = hasCredentials && Boolean(config?.enabled) && Boolean(config?.sender_allowlist?.length || config?.send_followups) && draft === null && sendDraft === null;

  const saveSenders = async () => {
    setBusy(true);
    try {
      const info = await call("put_api_integrations_name", { path: { name: "gmail" }, body: { name: "gmail", enabled: true, sender_allowlist: senders, send_followups: sendFollowups } });
      client.setQueryData(keys.integration("gmail"), info);
      setDraft(null);
      setSendDraft(null);
      toast("Gmail settings saved.", "success");
    } catch (e) {
      toast(friendlyError(e), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <StepFrame
      number={STEP}
      intro="Optional. Connect Gmail to import alerts from the senders you list. You can also grant permission to send scheduled follow-up replies."
      skip={{ label: "Skip Gmail", onClick: () => void finish(STEP, { gmail: { choice: "skipped" } }) }}
      primary={{ label: "Continue", editLabel: "Done", disabled: gmail.data?.status !== "ok", onClick: () => void finish(STEP, { gmail: { choice: "guide_read" } }) }}
      hint={gmail.data?.status === "ok" ? null : "Connect Gmail, or skip. You can come back to this step at any time."}
    >
      {gmail.isError ? <p role="alert" className="text-danger">{friendlyError(gmail.error)}</p> : null}
      <p className="flex items-center gap-2">Gmail: <Badge tone={gmail.data?.status === "ok" ? "success" : "neutral"}>{STATUS[gmail.data?.status ?? "off"]}</Badge></p>
      <details className="rounded-card border border-border bg-surface p-5">
        <summary className="cursor-pointer text-base font-medium">Set up Gmail</summary>
        <div className="mt-4 flex flex-col gap-6">
          <p className="text-text-secondary">You need your own Google Cloud project with the Gmail API switched on and an OAuth client. This takes about 15 minutes the first time.</p>
          {CREDENTIALS.map(([name, label]) => (
            <SecretField key={name} id={name.replace(":", "-")} label={label} info={secret(name)} onSave={(value) => putSecret.mutateAsync({ name, value }).then(() => toast("Saved.", "success"), (e: unknown) => toast(friendlyError(e), "error"))} />
          ))}
          <TokenList id="senders" label="Alert senders" hint="Add exact sender addresses for LinkedIn, Indeed, Wellfound or HiringCafe. Google Alerts (googlealerts-noreply@google.com) can import recognized links to these boards. You can also use a Google Alerts RSS feed." items={senders} max={MAX_SENDERS} onChange={setDraft} />
          {wrong.length ? <p role="alert" className="text-danger">These are not email addresses: {wrong.join(", ")}</p> : null}
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-1" checked={sendFollowups} onChange={(e) => setSendDraft(e.target.checked)} />
            Enable Gmail follow-up sending
          </label>
          {sendFollowups ? <p className="text-text-secondary">Reconnect to grant send access. Each job still needs its own schedule and an existing sent message. The app checks that thread before replying.</p> : null}
          <div className="flex flex-wrap gap-3">
            <Button variant="secondary" disabled={busy || (draft === null && sendDraft === null) || (!config?.enabled && !sendFollowups && !senders.length) || wrong.length > 0} onClick={() => void saveSenders()}>{sendDraft === null ? "Save senders" : "Save Gmail settings"}</Button>
            {ready ? <a className={buttonVariants()} href={urlFor("get_api_oauth_gmail_start")}>Connect Gmail</a> : null}
          </div>
          <p className="text-meta text-text-muted">{ready ? "Google opens in this tab. Afterwards you land on the Today page: choose Continue setup there." : "Save both credentials and add an alert sender or enable follow-up sending."}</p>
        </div>
      </details>
    </StepFrame>
  );
}
