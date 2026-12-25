import { Check, ChevronDown } from "lucide-react";
import { Select as SelectPrimitive } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

export const Select = SelectPrimitive.Root;
export const SelectValue = SelectPrimitive.Value;

export function SelectTrigger({ className, children, ...props }: ComponentProps<typeof SelectPrimitive.Trigger>) {
  return (
    <SelectPrimitive.Trigger
      className={cn(
        "flex h-9 min-w-32 items-center justify-between gap-2 rounded-control border border-border-strong bg-surface px-3 text-sm text-text disabled:opacity-50",
        className,
      )}
      {...props}
    >
      {children}
      <SelectPrimitive.Icon asChild>
        <ChevronDown className="size-4 text-text-secondary" aria-hidden />
      </SelectPrimitive.Icon>
    </SelectPrimitive.Trigger>
  );
}

export function SelectContent({ className, children, ...props }: ComponentProps<typeof SelectPrimitive.Content>) {
  return (
    <SelectPrimitive.Portal>
      <SelectPrimitive.Content
        position="popper"
        sideOffset={4}
        className={cn("z-50 min-w-[var(--radix-select-trigger-width)] rounded-card border border-border bg-surface p-1 shadow-pop", className)}
        {...props}
      >
        {/*
          The Viewport has to stay: it renders the collection slot Radix uses to find the items, so without it ArrowUp, ArrowDown, Home, End and
          typing do nothing in an open list. It also adds a small <style> element (hides the list's scrollbar), which the page's CSP blocks: that is
          one harmless console message when a list opens. The same rule is in src/styles/index.css, so nothing looks different.
        */}
        <SelectPrimitive.Viewport className="max-h-[var(--radix-select-content-available-height)]">{children}</SelectPrimitive.Viewport>
      </SelectPrimitive.Content>
    </SelectPrimitive.Portal>
  );
}

export function SelectItem({ className, children, ...props }: ComponentProps<typeof SelectPrimitive.Item>) {
  return (
    <SelectPrimitive.Item
      className={cn("relative flex h-8 cursor-default items-center rounded-control py-1 pr-8 pl-2 text-sm text-text outline-none data-[highlighted]:bg-surface-2", className)}
      {...props}
    >
      <SelectPrimitive.ItemText>{children}</SelectPrimitive.ItemText>
      <SelectPrimitive.ItemIndicator className="absolute right-2">
        <Check className="size-4" aria-hidden />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  );
}
