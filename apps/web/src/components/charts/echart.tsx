"use client";

import { BarChart, LineChart, PieChart, ScatterChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useTheme } from "@/components/theme-toggle";
import { useEffect, useRef } from "react";

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  ScatterChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  MarkLineComponent,
  SVGRenderer,
]);

export type EChartsOption = echarts.EChartsCoreOption;

const VAR = /var\((--[\w-]+)\)/g;

/** Replaces every "var(--token)" in an option with the token's current value (ECharts can't read CSS variables). */
export function resolveTokens<T>(value: T, read: (name: string) => string): T {
  if (typeof value === "string") {
    return (value.includes("var(--") ? value.replace(VAR, (_, name: string) => read(name) || "currentColor") : value) as T;
  }
  if (Array.isArray(value)) return value.map((v) => resolveTokens(v, read)) as T;
  if (value && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, resolveTokens(v, read)])) as T;
  }
  return value;
}

/** Mounts an ECharts instance (SVG renderer: crisp text, smaller output), resizes with its box. */
export function EChart({ option, label, height = 280 }: { option: EChartsOption; label: string; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    const instance = echarts.init(ref.current, null, { renderer: "svg" });
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  const theme = useTheme();
  useEffect(() => {
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const styles = getComputedStyle(document.documentElement);
    const resolved = resolveTokens(option, (name) => styles.getPropertyValue(name).trim());
    chart.current?.setOption({ animation: !reduced, ...resolved }, true);
  }, [option, theme]);

  return <div ref={ref} role="img" aria-label={label} style={{ height }} className="w-full" />;
}
