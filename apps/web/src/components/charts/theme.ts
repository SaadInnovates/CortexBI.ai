import { compact } from "@/lib/format";

/**
 * Colours are theme tokens (see app/globals.css). ECharts draws with plain colour values, so
 * EChart swaps each "var(--color-…)" for the current theme's value before drawing, and redraws
 * when the theme changes. Series: fixed order, never cycled, validated for both themes.
 */
const token = (name: string) => `var(--color-${name})`;

export const SERIES = [1, 2, 3, 4, 5].map((n) => token(`series-${n}`));
export const MAX_SERIES = SERIES.length;
export const MAX_SCATTER_SERIES = 3;
export const ANOMALY = token("flare");
export const EMBER = token("ember");

/** A lone series is drawn in ink, like the rest of the page; hues only tell several apart. */
export const ink = (i: number, count: number) => (count === 1 ? token("frost") : SERIES[i]);

export const INK = {
  text: token("frost"),
  muted: token("mist"),
  dim: token("dim"),
  grid: token("line"),
  surface: token("deep"),
  raised: token("raised"),
  border: token("line-strong"),
};

export const axisLabel = {
  color: INK.muted,
  fontFamily: "Geist, ui-sans-serif, system-ui",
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
  backgroundColor: INK.raised,
  borderColor: INK.border,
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
