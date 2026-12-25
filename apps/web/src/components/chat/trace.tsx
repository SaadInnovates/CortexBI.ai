"use client";

import { useGSAP } from "@gsap/react";
import gsap from "gsap";
import { useRef, useState } from "react";

export type TraceEntry = {
  agent: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  duration_ms: number;
  status: string;
  tool_calls?: string[];
  started_ms?: number;
};

export const AGENT_LABEL: Record<string, string> = {
  lead: "Lead analyst",
  data_analyst: "Data analyst",
  chart_designer: "Chart designer",
  assistant: "Analyst",
  narrative: "Summary writer",
  modeler: "Column roles",
};

const TOOL_LABEL: Record<string, string> = {
  ask_data_analyst: "asked the data analyst",
  ask_chart_designer: "asked the chart designer",
  run_sql: "ran SQL",
  get_findings: "read findings",
  make_chart: "drew a chart",
};

export const agentLabel = (agent: string) => AGENT_LABEL[agent] ?? agent.replaceAll("_", " ");

export function money(usd: number): string {
  if (usd === 0) return "$0";
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`;
}

export function seconds(ms: number): string {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

const tokens = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

/** "How this answer was made": every model call as a row on a shared timeline. */
export function Trace({ entries }: { entries: TraceEntry[] }) {
  const scope = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);

  useGSAP(
    () => {
      if (!open) return;
      const media = gsap.matchMedia();
      media.add("(prefers-reduced-motion: no-preference)", () => {
        gsap.from(".trace-bar", {
          scaleX: 0,
          transformOrigin: "left center",
          duration: 0.6,
          ease: "power3.out",
          stagger: 0.05,
        });
      });
      return () => media.revert();
    },
    { scope, dependencies: [open] },
  );

  if (entries.length === 0) return null;
  const end = Math.max(...entries.map((e) => (e.started_ms ?? 0) + e.duration_ms), 1);
  const cost = entries.reduce((sum, e) => sum + e.cost_usd, 0);
  const failed = entries.filter((e) => e.status !== "ok").length;
  const models = [...new Set(entries.map((e) => e.model))];

  return (
    <details
      className="group mt-4 rounded-lg border border-line bg-deep/60"
      onToggle={(event) => setOpen((event.target as HTMLDetailsElement).open)}
    >
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2.5 text-sm text-mist hover:text-frost">
        <span aria-hidden className="text-dim transition-transform group-open:rotate-90">
          ›
        </span>
        <span className="text-frost">How this answer was made</span>
        <span className="text-dim">
          {entries.length} model {entries.length === 1 ? "call" : "calls"}, {seconds(end)}, {money(cost)}
          {failed > 0 ? `, ${failed} failed` : ""}
        </span>
      </summary>
      <div ref={scope} className="border-t border-line px-4 pt-3 pb-4">
        <ol className="grid gap-2.5">
          {entries.map((e, i) => {
            const left = ((e.started_ms ?? 0) / end) * 100;
            const width = Math.max((e.duration_ms / end) * 100, 0.8);
            const tone = e.status !== "ok" ? "bg-danger" : e.agent === "lead" || e.agent === "assistant" ? "bg-signal" : "bg-agent";
            const tools = (e.tool_calls ?? []).map((t) => TOOL_LABEL[t] ?? t);
            return (
              <li key={i} className="grid grid-cols-1 gap-1 sm:grid-cols-[11rem_minmax(0,1fr)_9.5rem] sm:items-center sm:gap-4">
                <div className="min-w-0">
                  <p className="truncate text-sm text-frost">{agentLabel(e.agent)}</p>
                  <p className="truncate font-mono text-[0.7rem] text-dim">{e.model}</p>
                </div>
                <div className="min-w-0">
                  <div className="relative h-2 rounded-full bg-raised" aria-hidden>
                    <span
                      className={`trace-bar absolute inset-y-0 rounded-full ${tone}`}
                      style={{ left: `${left}%`, width: `${width}%` }}
                    />
                  </div>
                  {tools.length > 0 || e.status !== "ok" ? (
                    <p className="mt-1 truncate text-xs text-dim">
                      {e.status !== "ok" ? "Call failed" : `Then ${tools.join(", ")}`}
                    </p>
                  ) : null}
                </div>
                <p className="text-xs text-mist sm:text-right">
                  {seconds(e.duration_ms)} · {tokens(e.input_tokens)} in · {tokens(e.output_tokens)} out
                  <span className="block text-dim">{money(e.cost_usd)}</span>
                </p>
              </li>
            );
          })}
        </ol>
        <p className="mt-4 border-t border-line pt-3 text-xs text-dim">
          {models.length > 1 ? `${models.length} models: ${models.join(", ")}. ` : `Model: ${models[0]}. `}
          Times are measured from the moment the question arrived.
        </p>
      </div>
    </details>
  );
}
