import type { ChartSpec } from "@/components/charts/charts";
import type { Block, QueryResult } from "./blocks";

export type Step =
  | { kind: "agent"; agent: string; status: string; task?: string }
  | { kind: "tool_error"; message: string; agent?: string }
  | { kind: "query" | "chart"; index: number };

/** Replays a saved answer in the order it happened; anything the log doesn't mention goes last. */
export function savedBlocks(artifacts: Record<string, unknown>, messageId?: number): Block[] {
  const pin = (kind: "chart" | "query", index: number) =>
    messageId === undefined ? undefined : { message_id: messageId, kind, index };
  const queries = (artifacts.queries as QueryResult[] | undefined) ?? [];
  const charts = (artifacts.charts as ChartSpec[] | undefined) ?? [];
  const activity = (artifacts.activity as Step[] | undefined) ?? [];
  const usedQueries = new Set<number>();
  const usedCharts = new Set<number>();
  const blocks: Block[] = [];
  for (const step of activity) {
    if (step.kind === "query" && queries[step.index]) {
      usedQueries.add(step.index);
      blocks.push({ kind: "query", query: queries[step.index], pin: pin("query", step.index) });
    } else if (step.kind === "chart" && charts[step.index]) {
      usedCharts.add(step.index);
      blocks.push({ kind: "chart", chart: charts[step.index], pin: pin("chart", step.index) });
    } else if (step.kind === "agent") {
      blocks.push({ kind: "agent", agent: step.agent, status: step.status, task: step.task });
    } else if (step.kind === "tool_error") {
      blocks.push({ kind: "tool_error", message: step.message, agent: step.agent });
    }
  }
  queries.forEach((query, i) => usedQueries.has(i) || blocks.push({ kind: "query", query, pin: pin("query", i) }));
  charts.forEach((chart, i) => usedCharts.has(i) || blocks.push({ kind: "chart", chart, pin: pin("chart", i) }));
  return blocks;
}
