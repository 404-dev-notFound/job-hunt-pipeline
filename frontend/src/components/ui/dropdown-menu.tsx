import { DropdownMenu as MenuPrimitive } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

export const DropdownMenu = MenuPrimitive.Root;
export const DropdownMenuTrigger = MenuPrimitive.Trigger;
export const DropdownMenuSub = MenuPrimitive.Sub;

export function DropdownMenuContent({ className, ...props }: ComponentProps<typeof MenuPrimitive.Content>) {
  return (
    <MenuPrimitive.Portal>
      <MenuPrimitive.Content
        align="end"
        sideOffset={4}
        className={cn("z-50 min-w-48 rounded-card border border-border bg-surface p-1 shadow-pop", className)}
        {...props}
      />
    </MenuPrimitive.Portal>
  );
}

const item = "flex h-8 cursor-default items-center gap-2 rounded-control px-2 text-sm text-text outline-none data-[highlighted]:bg-surface-2 data-[disabled]:opacity-50";
export function DropdownMenuItem({ className, ...props }: ComponentProps<typeof MenuPrimitive.Item>) {
  return <MenuPrimitive.Item className={cn(item, className)} {...props} />;
}
export function DropdownMenuLabel({ className, ...props }: ComponentProps<typeof MenuPrimitive.Label>) {
  return <MenuPrimitive.Label className={cn("px-2 py-1 text-meta text-text-muted", className)} {...props} />;
}
export function DropdownMenuSubTrigger({ className, ...props }: ComponentProps<typeof MenuPrimitive.SubTrigger>) {
  return <MenuPrimitive.SubTrigger className={cn(item, "justify-between", className)} {...props} />;
}
export function DropdownMenuSubContent({ className, ...props }: ComponentProps<typeof MenuPrimitive.SubContent>) {
  return (
    <MenuPrimitive.Portal>
      <MenuPrimitive.SubContent className={cn("z-50 min-w-44 rounded-card border border-border bg-surface p-1 shadow-pop", className)} {...props} />
    </MenuPrimitive.Portal>
  );
}
