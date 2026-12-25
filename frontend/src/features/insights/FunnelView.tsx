import { FunnelChart } from "@/components/charts/funnel-chart";
import type { ChartRow } from "@/components/app/ChartCard";

// The chart defaults to a 2.2:1 aspect ratio, which at card width is taller than this box and spilled
// over the cards below it. Fill the box instead: the box owns the height, the chart takes it.
const FILL_BOX = { aspectRatio: "auto", height: "100%" } as const;

export default function FunnelView({ rows }: { rows: ChartRow[] }) {
  return (
    <div data-chart-box="funnel" className="relative h-56 w-full overflow-hidden">
      <FunnelChart data={rows.map((r) => ({ label: r.label, value: r.value }))} orientation="horizontal" color="var(--chart-1)" layers={2} showPercentage={false} style={FILL_BOX} />
    </div>
  );
}
