import { compact } from "@/lib/format";

/**
 * Categorical series colours, in fixed order (never cycled), validated with the dataviz
 * validator on the chart surface #0c1322: lightness band, chroma, adjacent CVD separation
 * (worst deutan ΔE 10.1), normal-vision floor and 3:1 contrast all pass; the first three
 * also pass all-pairs (scatter). Amber is deliberately absent: it means "anomaly".
 */
export const SERIES = ["#1f9fd0", "#e24d8b", "#0aac23", "#9887ef", "#00a888"] as const;
export const MAX_SERIES = SERIES.length;
export const MAX_SCATTER_SERIES = 3;
export const ANOMALY = "#f2a93b";

export const INK = { text: "#e7eef7", muted: "#8d9bb3", dim: "#5f6d86", grid: "#1d2943", surface: "#0c1322" };

export const axisLabel = {
  color: INK.muted,
  fontFamily: "var(--font-schibsted), ui-sans-serif, system-ui",
  fontSize: 12,
};

export const valueAxis = {
  type: "value" as const,
  axisLabel: { ...axisLabel, formatter: (v: number) => compact(v, 1).replace(/\.0(?=\D*$)/, "") },
  splitLine: { lineStyle: { color: INK.grid, width: 1, type: "solid" as const } },
  axisLine: { show: false },
  axisTick: { show: false },
};

export const categoryAxis = (data: string[]) => ({
  type: "category" as const,
  data,
  axisLabel: { ...axisLabel, hideOverlap: true },
  axisLine: { lineStyle: { color: INK.grid } },
  axisTick: { show: false },
});

export const tooltip = (trigger: "axis" | "item") => ({
  trigger,
  backgroundColor: "#121b2e",
  borderColor: "#2a3a5c",
  textStyle: { color: INK.text, fontSize: 13 },
  axisPointer: { type: "line" as const, lineStyle: { color: INK.dim, width: 1 } },
  valueFormatter: (v: unknown) => (typeof v === "number" ? v.toLocaleString("en-US", { maximumFractionDigits: 2 }) : String(v ?? "")),
});

export const legend = {
  top: 0,
  left: 0,
  icon: "roundRect",
  itemWidth: 12,
  itemHeight: 4,
  textStyle: { color: INK.muted, fontSize: 12 },
};

export const grid = (withLegend: boolean) => ({
  left: 8,
  right: 16,
  top: withLegend ? 36 : 12,
  bottom: 8,
  containLabel: true,
});
