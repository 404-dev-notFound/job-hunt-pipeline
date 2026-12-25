import { useId, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Card, Table, Td, Th } from "@/components/ui/misc";

export interface ChartRow {
  label: string;
  value: number;
}

const TABLE_ROW_REM = 2.5; // Th and Td are h-10

/** Title, a text summary (the chart's accessible name), the chart, and a table view of the same numbers. */
export function ChartCard({ title, summary, rows, valueLabel, children }: { title: string; summary: string; rows: ChartRow[]; valueLabel: string; children: ReactNode }) {
  const [asTable, setAsTable] = useState(false);
  const id = useId();
  return (
    <Card aria-labelledby={`${id}-title`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={`${id}-title`} className="text-base font-medium">{title}</h2>
        <Button variant="ghost" size="sm" aria-pressed={asTable} aria-controls={`${id}-body`} onClick={() => setAsTable((v) => !v)}>
          {asTable ? "View as chart" : "View as table"}
        </Button>
      </div>
      <p className="mt-1 text-text-secondary">{summary}</p>
      {/* The chart REPLACES the table in this one box (never both at once). The box is as tall as the table
          (header row + one row each, h-10), so toggling does not move the cards below it. */}
      <div id={`${id}-body`} data-chart-card-body className="relative mt-4" style={{ minHeight: `${(rows.length + 1) * TABLE_ROW_REM}rem` }}>
        {asTable ? (
          <Table aria-label={`${title} data`}>
            <thead><tr><Th>Group</Th><Th>{valueLabel}</Th></tr></thead>
            <tbody>
              {rows.map((r) => <tr key={r.label}><Td>{r.label}</Td><Td className="tabular">{r.value}</Td></tr>)}
            </tbody>
          </Table>
        ) : (
          <div role="img" aria-label={`${title}. ${summary}`}>{children}</div>
        )}
      </div>
    </Card>
  );
}

/** Horizontal bars with the numbers printed beside them, so nothing depends on colour or hover. */
export function BarList({ rows, max }: { rows: ChartRow[]; max?: number }) {
  const top = max ?? Math.max(1, ...rows.map((r) => r.value));
  return (
    <ul className="flex flex-col gap-2">
      {rows.map((r) => (
        <li key={r.label} className="grid grid-cols-[8rem_1fr_3rem] items-center gap-3">
          <span className="text-text-secondary">{r.label}</span>
          <span className="h-3 rounded-chip bg-surface-2">
            <span className="block h-3 rounded-chip" style={{ width: `${(r.value / top) * 100}%`, background: "var(--chart-1)" }} />
          </span>
          <span className="tabular text-right font-medium">{r.value}</span>
        </li>
      ))}
    </ul>
  );
}
