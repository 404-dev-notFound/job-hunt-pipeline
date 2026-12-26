import { Check, CircleX, Clock, LoaderCircle, Minus, TriangleAlert } from "lucide-react";
import { Badge, type BadgeTone } from "@/components/ui/misc";

const ICON = { success: Check, warning: TriangleAlert, danger: CircleX, neutral: Minus, accent: Clock } as const;

/** Word plus icon, so a state is never colour alone. The spinner stands still when the user prefers less motion. */
export function StateBadge({ text, tone, busy = false }: { text: string; tone: BadgeTone; busy?: boolean }) {
  const Icon = busy ? LoaderCircle : ICON[tone];
  return (
    <Badge tone={tone} className="whitespace-nowrap">
      <Icon className={busy ? "size-3 animate-spin motion-reduce:animate-none" : "size-3"} aria-hidden />
      {text}
    </Badge>
  );
}
