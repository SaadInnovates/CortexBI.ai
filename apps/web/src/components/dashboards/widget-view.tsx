"use client";

import { DataTable, QueryChart, type ChartSpec } from "@/components/charts/charts";
import type { Widget } from "@/lib/api/client";

/** The body of a widget: a chart, a table or a note. The frame and title belong to the caller. */
export function WidgetView({ widget }: { widget: Widget }) {
  const spec = widget.spec as Record<string, unknown>;
  if (widget.kind === "chart") {
    return <QueryChart spec={{ ...(spec as unknown as ChartSpec), title: widget.title }} framed={false} height={240} />;
  }
  if (widget.kind === "table") {
    const columns = (spec.columns as string[] | undefined) ?? [];
    const rows = (spec.rows as Record<string, unknown>[] | undefined) ?? [];
    const total = Number(spec.row_count ?? rows.length);
    return (
      <div className="grid gap-2">
        <DataTable columns={columns} rows={rows} caption={widget.title} />
        {total > rows.length && (
          <p className="text-xs text-dim">
            First {rows.length.toLocaleString("en-US")} of {total.toLocaleString("en-US")} rows.
          </p>
        )}
      </div>
    );
  }
  // Notes are shown as typed: plain text, never parsed as markup.
  return <p className="whitespace-pre-wrap text-mist">{String(spec.text ?? "")}</p>;
}
