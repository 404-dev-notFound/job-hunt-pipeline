import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { call } from "@/api/client";
import { keys, useIngestTokens } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Label } from "@/components/ui/input";
import { useAnnouncer } from "@/lib/announcer";
import { formatDateTime } from "@/lib/jobs";

export function TokensSettings() {
  const tokens = useIngestTokens();
  const client = useQueryClient();
  const { toast } = useAnnouncer();
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState<"extension" | "contrib">("extension");
  const [created, setCreated] = useState<string | null>(null);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    try {
      const result = await call("post_api_ingest_tokens", { body: { label: label.trim(), client: kind } });
      setCreated(result.token);
      setLabel("");
      await client.invalidateQueries({ queryKey: keys.tokens });
    } catch (error) {
      toast(error instanceof Error ? error.message : "Could not create the token.", "error");
    }
  };
  const revoke = async (id: number) => {
    await call("delete_api_ingest_tokens_id", { path: { id } });
    await client.invalidateQueries({ queryKey: keys.tokens });
    toast("Token revoked.", "success");
  };

  return (
    <Card aria-labelledby="tokens-heading">
      <h2 id="tokens-heading" className="text-base font-medium">Connection tokens</h2>
      <p className="mt-1 text-text-secondary">Tokens let the browser extension or a helper script save postings here. A token is shown once, then only its label is kept.</p>
      <ul className="mt-3 flex flex-col divide-y divide-border">
        {(tokens.data ?? []).map((t) => (
          <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>{t.label} <span className="text-text-muted">({t.client}, created {formatDateTime(t.created_at)})</span></span>
            <Button size="sm" variant="secondary" onClick={() => void revoke(t.id)} aria-label={`Revoke ${t.label}`}>Revoke</Button>
          </li>
        ))}
      </ul>
      <form onSubmit={(e) => void create(e)} className="mt-4 flex flex-wrap items-end gap-3">
        <Field id="token-label" label="Label"><Input id="token-label" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={80} required /></Field>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="token-kind">Used by</Label>
          <Select value={kind} onValueChange={(v) => setKind(v as typeof kind)}>
            <SelectTrigger id="token-kind"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="extension">Browser extension</SelectItem><SelectItem value="contrib">Helper script</SelectItem></SelectContent>
          </Select>
        </div>
        <Button type="submit" disabled={!label.trim()}>Create token</Button>
      </form>
      {created ? (
        <div role="status" className="mt-4 rounded-control bg-warning-bg p-3 text-warning">
          <p className="font-medium">Copy this token now. It will not be shown again.</p>
          <code className="mt-1 block break-all font-mono text-dense">{created}</code>
          <Button size="sm" variant="secondary" className="mt-2" onClick={() => setCreated(null)}>I have copied it</Button>
        </div>
      ) : null}
    </Card>
  );
}
