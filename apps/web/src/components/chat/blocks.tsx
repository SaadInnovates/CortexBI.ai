"use client";

import { DataTable, QueryChart, QueryDisclosure, type ChartSpec } from "@/components/charts/charts";
import type { PinSource } from "@/components/dashboards/pin-button";
import type { ReactNode } from "react";

export type QueryResult = {
  sql: string;
  purpose?: string;
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  truncated: boolean;
  agent?: string;
};

export type Block =
  | { kind: "agent"; agent: string; status: string; task?: string }
  | { kind: "query"; query: QueryResult; pin?: PinSource }
  | { kind: "chart"; chart: ChartSpec; pin?: PinSource }
  | { kind: "tool_error"; message: string; agent?: string }
  | { kind: "error"; message: string };

const AGENT_NAMES: Record<string, string> = { data_analyst: "Data analyst", chart_designer: "Chart designer" };
export const agentName = (agent: string) => AGENT_NAMES[agent] ?? agent.replaceAll("_", " ");

const STATUS: Record<string, string> = {
  finished: "finished",
  failed: "couldn't finish",
  stopped: "stopped early",
};

/** One agent's delegation, collapsed to a single line once it ends. */
export function AgentLine({ agent, task, status }: { agent: string; task?: string; status: string }) {
  const running = status === "started";
  return (
    <p className="flex items-start gap-2 text-sm text-mist">
      <span
        aria-hidden="true"
        className={`mt-1.5 size-2 shrink-0 rounded-full bg-agent ${running ? "animate-pulse" : "opacity-60"}`}
      />
      <span>
        <span className="text-agent">{agentName(agent)}</span>
        {running ? ` is working: ${task ?? ""}` : ` ${STATUS[status] ?? status}${task ? `: ${task}` : "."}`}
      </span>
    </p>
  );
}

export function QueryCard({ query, actions }: { query: QueryResult; actions?: ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-2 rounded-lg border border-line bg-deep p-4">
      <div className="flex items-start justify-between gap-3">
      <p className="text-sm text-mist">
        {query.purpose ? query.purpose.replace(/^./, (c) => c.toUpperCase()) : "Query"}
        {query.agent ? ` (${agentName(query.agent)})` : ""}, {query.row_count.toLocaleString("en-US")}{" "}
        {query.row_count === 1 ? "row" : "rows"}
        {query.truncated ? ", first rows only" : ""}
      </p>
      {actions}
      </div>
      {query.rows.length > 0 && (
        <DataTable columns={query.columns} rows={query.rows.slice(0, 100)} caption={query.purpose || "Query result"} />
      )}
      <QueryDisclosure sql={query.sql} summary="SQL" />
    </div>
  );
}

/** Renders the activity of one answer in the order it happened. */
export function Blocks({ blocks, renderPin }: { blocks: Block[]; renderPin?: (pin: PinSource) => ReactNode }) {
  // Show each delegation once: the latest status for an agent replaces its "started" line.
  const agentIndex = new Map<string, number>();
  const shown: Block[] = [];
  for (const block of blocks) {
    if (block.kind === "agent") {
      const at = agentIndex.get(block.agent);
      if (at !== undefined && block.status !== "started") {
        const previous = shown[at] as Extract<Block, { kind: "agent" }>;
        shown[at] = { ...block, task: previous.task };
        agentIndex.delete(block.agent);
        continue;
      }
      agentIndex.set(block.agent, shown.length);
    }
    shown.push(block);
  }

  return (
    <div className="grid grid-cols-1 gap-3">
      {shown.map((block, i) => {
        switch (block.kind) {
          case "agent":
            return <AgentLine key={i} agent={block.agent} task={block.task} status={block.status} />;
          case "query":
            return (
              <QueryCard key={i} query={block.query} actions={block.pin && renderPin?.(block.pin)} />
            );
          case "chart":
            return <QueryChart key={i} spec={block.chart} actions={block.pin && renderPin?.(block.pin)} />;
          case "tool_error":
            return (
              <p key={i} className="text-sm text-mist">
                A query was rejected and retried: {block.message}
              </p>
            );
          case "error":
            return (
              <p key={i} role="alert" className="rounded-md border border-danger/50 px-3 py-2 text-sm text-danger">
                {block.message}
              </p>
            );
        }
      })}
    </div>
  );
}
