import { Plus, X } from "lucide-react";
import { useState, type ClipboardEvent, type KeyboardEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";

export const MAX_ITEM_CHARS = 100; // backend/jhp/onboarding/profile.py

/** Adds typed or pasted text (commas and new lines separate items), without blanks or duplicates. */
export function addItems(items: readonly string[], text: string, max: number): string[] {
  const out = [...items];
  for (const raw of text.split(/[,\n]/)) {
    const item = raw.trim().replace(/\s+/g, " ").slice(0, MAX_ITEM_CHARS);
    if (item && out.length < max && !out.some((x) => x.toLowerCase() === item.toLowerCase())) out.push(item);
  }
  return out;
}

interface TokenListProps {
  id: string;
  label: string;
  hint: string;
  items: readonly string[];
  onChange: (items: string[]) => void;
  max: number;
  suggestions?: readonly string[];
}

/** An editable list of short texts. Enter or Add adds an item; every item has its own remove button. */
export function TokenList({ id, label, hint, items, onChange, max, suggestions = [] }: TokenListProps) {
  const [text, setText] = useState("");
  const add = (value: string) => {
    if (value.trim()) onChange(addItems(items, value, max));
    setText("");
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    event.preventDefault();
    add(text);
  };
  const onPaste = (event: ClipboardEvent) => {
    const pasted = event.clipboardData.getData("text");
    if (!/[,\n]/.test(pasted)) return;
    event.preventDefault();
    add(`${text}${pasted}`);
  };
  const open = suggestions.filter((s) => !items.some((x) => x.toLowerCase() === s.toLowerCase()));
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor={id}>{label}</Label>
      <div className="flex gap-2">
        {/* Leaving the field keeps what was typed, so Continue never drops it. */}
        <Input id={id} value={text} maxLength={MAX_ITEM_CHARS} autoComplete="off" aria-describedby={`${id}-hint`} disabled={items.length >= max} onChange={(e) => setText(e.target.value)} onKeyDown={onKeyDown} onPaste={onPaste} onBlur={() => add(text)} />
        <Button variant="secondary" onClick={() => add(text)} aria-label={`Add to ${label}`}><Plus aria-hidden />Add</Button>
      </div>
      <p id={`${id}-hint`} className="text-meta text-text-muted">{hint}</p>
      {items.length ? (
        <ul aria-label={`${label} added`} className="flex flex-wrap gap-2">
          {items.map((item) => (
            <li key={item} className="flex items-center gap-1 rounded-control border border-border bg-surface-2 pl-2 text-sm">
              <span className="break-all">{item}</span>
              <button type="button" aria-label={`Remove ${item}`} className="flex size-7 items-center justify-center rounded-control hover:bg-surface" onClick={() => onChange(items.filter((x) => x !== item))}><X className="size-3.5" aria-hidden /></button>
            </li>
          ))}
        </ul>
      ) : null}
      {open.length ? (
        <div role="group" aria-label={`Suggestions for ${label}`} className="flex flex-wrap gap-2">
          {open.map((s) => <Button key={s} size="sm" variant="ghost" aria-label={`Add ${s}`} onClick={() => onChange(addItems(items, s, max))}><Plus aria-hidden />{s}</Button>)}
        </div>
      ) : null}
    </div>
  );
}
