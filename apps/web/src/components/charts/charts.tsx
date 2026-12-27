"use client";

import { cell, compact } from "@/lib/format";
import { useId, useMemo, useState, type ReactNode } from "react";
import { EChart, type EChartsOption } from "./echart";
import {
  INK,
  MAX_SCATTER_SERIES,
  MAX_SERIES,
  SERIES,
  categoryAxis,
  grid,
  ink,
  legend,
  tooltip,
  valueAxis,
} from "./theme";

export type ChartSpec = {
  kind: "bar" | "line" | "area" | "pie" | "scatter";
  title: string;
  x: string;
  y: string[];
  sql?: string;
  data: Record<string, unknown>[];
};

// No value (a group with no rows for that x) is a gap in the line, not a drop to zero.
const num = (v: unknown) => (typeof v === "number" ? v : v === null || v === undefined || v === "" ? null : Number(v));

function queryOption(spec: ChartSpec): { option: EChartsOption; shown: string[]; kind: ChartSpec["kind"] } {
  const categories = spec.data.map((row) => String(row[spec.x] ?? ""));
  // A pie only works for a few parts of a whole; otherwise compare them as bars.
  const kind = spec.kind === "pie" && (categories.length > MAX_SERIES || spec.y.length > 1) ? "bar" : spec.kind;
  const cap = kind === "scatter" ? MAX_SCATTER_SERIES : MAX_SERIES;
  const shown = spec.y.slice(0, cap);
  const many = shown.length > 1;

  if (kind === "pie") {
    const metric = shown[0];
    return {
      kind,
      shown,
      option: {
        tooltip: tooltip("item"),
        legend: { ...legend, type: "scroll" },
        series: [
          {
            type: "pie",
            radius: ["48%", "72%"],
            top: 28,
            itemStyle: { borderColor: INK.surface, borderWidth: 2 },
            label: { show: false },
            data: spec.data.map((row, i) => ({
              name: String(row[spec.x]),
              value: num(row[metric]),
              itemStyle: { color: SERIES[i] },
            })),
          },
        ],
      },
    };
  }

  if (kind === "scatter") {
    return {
      kind,
      shown,
      option: {
        grid: grid(many),
        legend: many ? legend : undefined,
        tooltip: tooltip("item"),
        xAxis: { ...valueAxis, name: spec.x, nameLocation: "middle", nameGap: 28, nameTextStyle: { color: INK.muted } },
        yAxis: valueAxis,
        series: shown.map((metric, i) => ({
          name: metric,
          type: "scatter",
          symbolSize: 9,
          itemStyle: { color: ink(i, shown.length), borderColor: INK.surface, borderWidth: 2 },
          data: spec.data.map((row) => [num(row[spec.x]), num(row[metric])]),
        })),
      },
    };
  }

  return {
    kind,
    shown,
    option: {
      grid: grid(many),
      legend: many ? legend : undefined,
      tooltip: tooltip("axis"),
      xAxis: categoryAxis(categories),
      yAxis: valueAxis,
      series: shown.map((metric, i) =>
        kind === "bar"
          ? {
              name: metric,
              type: "bar",
              barMaxWidth: 24,
              barGap: "12%",
              itemStyle: { color: ink(i, shown.length), borderRadius: [4, 4, 0, 0] },
              data: spec.data.map((row) => num(row[metric])),
            }
          : {
              name: metric,
              type: "line",
              smooth: false,
              showSymbol: false,
              symbolSize: 8,
              lineStyle: { width: 2, color: ink(i, shown.length), cap: "round", join: "round" },
              itemStyle: { color: ink(i, shown.length), borderColor: INK.surface, borderWidth: 2 },
              areaStyle: kind === "area" ? { color: ink(i, shown.length), opacity: 0.1 } : undefined,
              data: spec.data.map((row) => num(row[metric])),
            },
      ),
    },
  };
}

export function DataTable({
  columns,
  rows,
  caption,
  highlight,
}: {
  columns: string[];
  rows: Record<string, unknown>[];
  caption?: string;
  highlight?: (row: Record<string, unknown>) => boolean;
}) {
  return (
    // Focusable, so keyboard users can scroll a long table with the arrow keys.
    <div
      tabIndex={0}
      role="region"
      aria-label={caption ?? "Table"}
      className="max-h-80 overflow-auto rounded-md border border-line"
    >
      <table className="w-full text-sm">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead className="sticky top-0 bg-raised text-left text-mist">
          <tr>
            {columns.map((column) => (
              <th
                key={column}
                scope="col"
                className={`whitespace-nowrap px-3 py-2 font-normal ${typeof rows[0]?.[column] === "number" ? "text-right" : ""}`}
              >
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((row, i) => (
            <tr key={i} className={highlight?.(row) ? "bg-flare/10" : undefined}>
              {columns.map((column) => (
                <td
                  key={column}
                  className={`whitespace-nowrap px-3 py-1.5 ${typeof row[column] === "number" ? "text-right" : ""}`}
                >
                  {cell(row[column])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A chart an agent made: the chart, a table view of the same rows, and the query behind it. */
export function QueryChart({
  spec,
  actions,
  framed = true,
  height,
}: {
  spec: ChartSpec;
  /** Extra controls next to the table/chart toggle (e.g. a Pin button). */
  actions?: ReactNode;
  /** Unframed: no card, title for screen readers only, no SQL (a dashboard widget draws its own frame). */
  framed?: boolean;
  height?: number;
}) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const { option, shown } = useMemo(() => queryOption(spec), [spec]);
  const tableId = useId();
  const columns = [spec.x, ...spec.y];
  const hidden = spec.y.length - shown.length;

  return (
    <figure className={`grid grid-cols-1 gap-3 ${framed ? "rounded-lg border border-line bg-deep p-4" : ""}`}>
      <div className={`flex flex-wrap items-baseline gap-2 ${framed ? "justify-between" : "justify-end"}`}>
        <figcaption className={framed ? "font-semibold" : "sr-only"}>{spec.title}</figcaption>
        <span className="flex items-center gap-3">
        {actions}
        <button
          type="button"
          className="text-sm text-mist hover:text-frost"
          aria-controls={tableId}
          aria-pressed={view === "table"}
          onClick={() => setView(view === "chart" ? "table" : "chart")}
        >
          {view === "chart" ? "Show as table" : "Show as chart"}
        </button>
        </span>
      </div>
      <div id={tableId}>
        {view === "chart" ? (
          <EChart
            option={option}
            height={height}
            label={`${spec.title}: ${spec.kind} chart of ${shown.join(", ")} by ${spec.x}`}
          />
        ) : (
          <DataTable columns={columns} rows={spec.data} caption={spec.title} />
        )}
      </div>
      {hidden > 0 && view === "chart" && (
        <p className="text-xs text-dim">
          {hidden} more {hidden === 1 ? "series is" : "series are"} in the table view.
        </p>
      )}
      {framed && spec.sql && <QueryDisclosure sql={spec.sql} />}
    </figure>
  );
}

export function QueryDisclosure({ sql, summary = "Query" }: { sql: string; summary?: string }) {
  return (
    <details className="group text-sm">
      <summary className="cursor-pointer text-mist hover:text-frost">{summary}</summary>
      <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded-md border border-line bg-abyss p-3 font-mono text-xs leading-relaxed text-mist">
        <code>{sql}</code>
      </pre>
    </details>
  );
}

export type SeriesPoint = { period: string; value: number };
export type ForecastPoint = { period: string; value: number; lower_80: number; upper_80: number };

const month = (iso: string) =>
  new Date(iso).toLocaleDateString("en-US", { month: "short", year: "2-digit", timeZone: "UTC" });

/** Actuals as a solid line, the forecast dashed with its 80% range as a light wash. */
export function ForecastChart({
  metric,
  points,
  forecast,
}: {
  metric: string;
  points: SeriesPoint[];
  forecast: ForecastPoint[];
}) {
  const option = useMemo<EChartsOption>(() => {
    const periods = [...points.map((p) => p.period), ...forecast.map((f) => f.period)];
    const last = points.at(-1);
    const pad = (n: number) => Array<null>(n).fill(null);
    const actual = [...points.map((p) => p.value), ...pad(forecast.length)];
    // The forecast line starts at the last actual so the two connect.
    const projected = [...pad(points.length - 1), last?.value ?? null, ...forecast.map((f) => f.value)];
    const lower = [...pad(points.length - 1), last?.value ?? null, ...forecast.map((f) => f.lower_80)];
    const band = [...pad(points.length - 1), 0, ...forecast.map((f) => f.upper_80 - f.lower_80)];
    const color = INK.text;
    return {
      grid: grid(true),
      legend: { ...legend, data: ["Actual", "Forecast", "80% range"] },
      tooltip: {
        ...tooltip("axis"),
        formatter: (items: { seriesName: string; value: number | null; axisValueLabel: string; dataIndex: number }[]) => {
          const first = items[0];
          if (!first) return "";
          const i = first.dataIndex - points.length;
          const lines = [`<b>${first.axisValueLabel}</b>`];
          if (i < 0) lines.push(`Actual: ${compact(points[first.dataIndex]?.value ?? 0)}`);
          else if (forecast[i]) {
            lines.push(`Forecast: ${compact(forecast[i].value)}`);
            lines.push(`80% range: ${compact(forecast[i].lower_80)} to ${compact(forecast[i].upper_80)}`);
          }
          return lines.join("<br/>");
        },
      },
      xAxis: categoryAxis(periods.map(month)),
      yAxis: valueAxis,
      series: [
        {
          name: "80% range base",
          type: "line",
          stack: "band",
          data: lower,
          lineStyle: { opacity: 0 },
          showSymbol: false,
          silent: true,
          tooltip: { show: false },
        },
        {
          name: "80% range",
          type: "line",
          stack: "band",
          data: band,
          lineStyle: { opacity: 0 },
          showSymbol: false,
          areaStyle: { color, opacity: 0.12 },
          itemStyle: { color },
          silent: true,
        },
        {
          name: "Actual",
          type: "line",
          data: actual,
          showSymbol: false,
          lineStyle: { width: 2, color },
          itemStyle: { color },
        },
        {
          name: "Forecast",
          type: "line",
          data: projected,
          showSymbol: false,
          lineStyle: { width: 2, color, type: [6, 4] },
          itemStyle: { color },
        },
      ],
    };
  }, [points, forecast]);

  return <EChart option={option} label={`${metric}: actual values and forecast with 80% range`} height={300} />;
}
