import { useState, type FormEvent } from "react";
import type { SecretInfo } from "@/api/generated/types";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";

interface SecretFieldProps {
  id: string;
  label: string;
  info: SecretInfo | undefined;
  onSave: (value: string) => Promise<unknown>;
  onDelete?: () => Promise<unknown>;
}

/**
 * Write-only secret input. The saved value is never fetched or shown (only the last four characters
 * the API returns), the field is cleared right after saving, and pasting is allowed.
 */
export function SecretField({ id, label, info, onSave, onDelete }: SecretFieldProps) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const saved = Boolean(info?.last4);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!value) return;
    setBusy(true);
    try {
      await onSave(value);
    } finally {
      setValue("");
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-2">
      <Label htmlFor={id}>{label}</Label>
      <p id={`${id}-state`} className="text-meta text-text-muted">
        {saved ? `A key ending in ${info?.last4} is saved. It cannot be shown again.` : "No key saved."}
      </p>
      <div className="flex flex-wrap gap-2">
        <Input
          id={id}
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={saved ? "Paste a new key to replace it" : "Paste your key"}
          aria-describedby={`${id}-state`}
          className="max-w-md flex-1"
        />
        <Button type="submit" disabled={!value || busy}>{saved ? "Replace key" : "Save key"}</Button>
        {saved && onDelete ? <Button type="button" variant="secondary" onClick={() => void onDelete()}>Remove key</Button> : null}
      </div>
    </form>
  );
}
