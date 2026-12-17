import { FunnelChart } from "@/components/charts/funnel-chart";
import type { ChartRow } from "@/components/app/ChartCard";

export default function FunnelView({ rows }: { rows: ChartRow[] }) {
  return (
    <div className="h-56 w-full">
      <FunnelChart data={rows.map((r) => ({ label: r.label, value: r.value }))} orientation="horizontal" color="var(--chart-1)" layers={2} showPercentage={false} />
    </div>
  );
}
