"use client";

import { EChart, type EChartsOption } from "@/components/charts/echart";
import { EMBER, INK, axisLabel, legend, tooltip } from "@/components/charts/theme";
import { money } from "@/components/chat/trace";
import { StatusLabel } from "@/components/app/status";
import { ago } from "@/lib/format";
import { useAiUsage, useAlerts, useConversations, useDatasets, useRuns } from "@/lib/queries";
import { ArrowDownRight, ArrowUpRight, BarChart3, Bell, MessagesSquare, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useMemo, type ReactNode } from "react";

const DAY = 86_400_000;

/** A local calendar day, so "today" and the weekday labels match the reader's clock. */
const dayKey = (d: Date) => `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
const startOfToday = () => {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  return d;
};

function Card({ title, aside, children, className = "" }: { title: string; aside?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section aria-label={title} className={`flex min-w-0 flex-col rounded-[1.75rem] border border-line bg-deep p-6 shadow-card ${className}`}>
      <div className="flex items-start justify-between gap-4">
        <h2 className="text-sm text-mist">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** Counts per local day of everything that happened in the workspace. */
function useDailyActivity(workspaceId: string) {
  const { data: runs } = useRuns(workspaceId);
  const { data: conversations } = useConversations(workspaceId);
  const { data: alerts } = useAlerts(workspaceId, false);
  return useMemo(() => {
    const started = new Map<string, number>();
    const all = new Map<string, number>();
    const add = (map: Map<string, number>, iso: string) => {
      const key = dayKey(new Date(iso));
      map.set(key, (map.get(key) ?? 0) + 1);
    };
    for (const r of runs ?? []) {
      add(started, r.created_at);
      add(all, r.created_at);
    }
    for (const c of conversations ?? []) {
      add(started, c.created_at);
      add(all, c.created_at);
    }
    for (const a of alerts?.items ?? []) add(all, a.created_at);
    return { started, all, ready: runs !== undefined && conversations !== undefined };
  }, [runs, conversations, alerts]);
}

/** AI spend over the last 30 days against the 30 before, split into questions and analyses. */
export function SpendTrend({ workspaceId }: { workspaceId: string }) {
  const { data: usage } = useAiUsage(workspaceId, 60);
  const view = useMemo(() => {
    if (!usage) return null;
    const recent = usage.daily.slice(-30);
    const prior = usage.daily.slice(-60, -30);
    const cost = (d: (typeof usage.daily)[number]) => d.chat_cost_usd + d.analysis_cost_usd + (d.other_cost_usd ?? 0);
    const total = recent.reduce((s, d) => s + cost(d), 0);
    const before = prior.reduce((s, d) => s + cost(d), 0);
    const change = before > 0 ? ((total - before) / before) * 100 : null;
    const days = recent.map((d) =>
      new Date(`${d.date}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" }),
    );
    const line = (name: string, color: string, data: number[]) => ({
      name,
      type: "line" as const,
      data,
      showSymbol: false,
      symbolSize: 8,
      lineStyle: { width: 2, color, cap: "round" as const, join: "round" as const },
      itemStyle: { color, borderColor: INK.surface, borderWidth: 2 },
      emphasis: { focus: "series" as const },
    });
    const option: EChartsOption = {
      grid: { left: 8, right: 16, top: 36, bottom: 4, containLabel: true },
      legend: { ...legend, data: ["Questions", "Analyses"] },
      tooltip: { ...tooltip("axis"), valueFormatter: (v: unknown) => money(Number(v ?? 0)) },
      xAxis: {
        type: "category",
        data: days,
        boundaryGap: false,
        axisLine: { lineStyle: { color: INK.grid } },
        axisTick: { show: false },
        axisLabel: { ...axisLabel, hideOverlap: true },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: INK.grid, type: "dashed" } },
        axisLabel: { ...axisLabel, formatter: (v: number) => money(v) },
      },
      series: [
        line("Questions", INK.text, recent.map((d) => d.chat_cost_usd)),
        line("Analyses", EMBER, recent.map((d) => d.analysis_cost_usd + (d.other_cost_usd ?? 0))),
      ],
    };
    return { total, change, option };
  }, [usage]);

  return (
    <Card
      title="AI spend, last 30 days"
      className="lg:col-span-2"
      aside={
        <Link href={`/w/${workspaceId}/usage`} className="rounded-full border border-line px-3 py-1 text-xs text-mist hover:border-line-strong hover:text-frost">
          See usage
        </Link>
      }
    >
      {view ? (
        <>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <p className="title text-[2.25rem] tabular-nums">{money(view.total)}</p>
            {view.change === null ? (
              <span className="rounded-full bg-raised px-2.5 py-1 text-xs text-mist">Nothing spent in the 30 days before</span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded-full bg-raised px-2.5 py-1 text-xs font-medium tabular-nums">
                {view.change >= 0 ? <ArrowUpRight aria-hidden className="size-3.5" /> : <ArrowDownRight aria-hidden className="size-3.5" />}
                {view.change >= 0 ? "+" : ""}
                {view.change.toFixed(0)}% on the 30 days before
              </span>
            )}
          </div>
          <div className="mt-4">
            <EChart option={view.option} height={230} label="AI spend per day over the last 30 days, questions and analyses" />
          </div>
        </>
      ) : (
        <div className="mt-6 h-[230px] animate-pulse rounded-2xl bg-raised" />
      )}
    </Card>
  );
}

/** Analyses and conversations started on each of the last seven days; today stands out. */
export function WeekBars({ workspaceId }: { workspaceId: string }) {
  const { started, ready } = useDailyActivity(workspaceId);
  const view = useMemo(() => {
    const today = startOfToday();
    const days = Array.from({ length: 7 }, (_, i) => new Date(today.getTime() - (6 - i) * DAY));
    const counts = days.map((d) => started.get(dayKey(d)) ?? 0);
    const total = counts.reduce((a, b) => a + b, 0);
    const max = Math.max(...counts, 1);
    const option: EChartsOption = {
      grid: { left: 0, right: 0, top: 8, bottom: 0, containLabel: true },
      tooltip: { ...tooltip("axis"), axisPointer: { type: "none" } },
      xAxis: {
        type: "category",
        data: days.map((d, i) => (i === 6 ? "Today" : d.toLocaleDateString("en-US", { weekday: "short" }))),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { ...axisLabel, color: INK.dim },
      },
      yAxis: { type: "value", max, show: false },
      series: [
        {
          name: "Started",
          type: "bar",
          barWidth: "46%",
          showBackground: true,
          backgroundStyle: { color: INK.raised, borderRadius: 8 },
          itemStyle: { borderRadius: 8 },
          data: counts.map((value, i) => ({ value, itemStyle: { color: i === 6 ? EMBER : INK.muted } })),
        },
      ],
    };
    return { total, option };
  }, [started]);

  return (
    <Card title="Started this week">
      <p className="title mt-2 text-[2.25rem] tabular-nums">{ready ? view.total : "\u2013"}</p>
      <p className="text-sm text-dim">Analyses and conversations, last 7 days</p>
      <div className="mt-4 flex-1">
        <EChart option={view.option} height={196} label="Analyses and conversations started on each of the last seven days" />
      </div>
    </Card>
  );
}

const LEVELS = ["bg-raised", "bg-frost/20", "bg-frost/45", "bg-frost/70", "bg-frost"];

/** Twelve weeks of activity, one square per day: analyses, conversations and alerts. */
export function ActivityGrid({ workspaceId }: { workspaceId: string }) {
  const { all } = useDailyActivity(workspaceId);
  const view = useMemo(() => {
    const today = startOfToday();
    // Columns are weeks starting Monday; the last column holds today.
    const offset = (today.getDay() + 6) % 7;
    const first = new Date(today.getTime() - (11 * 7 + offset) * DAY);
    const cells = Array.from({ length: 12 * 7 }, (_, i) => {
      const date = new Date(first.getTime() + i * DAY);
      return { date, count: date > today ? null : (all.get(dayKey(date)) ?? 0) };
    });
    const counts = cells.map((c) => c.count ?? 0);
    const max = Math.max(...counts, 0);
    const total = counts.reduce((a, b) => a + b, 0);
    const busiest = cells.reduce((best, c) => ((c.count ?? 0) > (best.count ?? 0) ? c : best), cells[0]);
    const level = (n: number) => (n === 0 || max === 0 ? 0 : Math.min(4, Math.ceil((n / max) * 4)));
    return { cells, total, busiest, level };
  }, [all]);
  const fmt = (d: Date) => d.toLocaleDateString("en-US", { month: "short", day: "numeric" });

  return (
    <Card title="Activity, last 12 weeks">
      <p className="title mt-2 text-[2.25rem] tabular-nums">{view.total}</p>
      <p className="text-sm text-dim">
        {view.total > 0 && view.busiest.count
          ? `Busiest day ${fmt(view.busiest.date)}, with ${view.busiest.count}`
          : "Analyses, conversations and alerts"}
      </p>
      <div aria-hidden className="mt-5 grid grid-flow-col grid-rows-7 gap-1">
        {view.cells.map(({ date, count }) => (
          <span
            key={date.getTime()}
            title={count === null ? undefined : `${fmt(date)}: ${count}`}
            className={`aspect-square rounded-[4px] ${count === null ? "bg-transparent" : LEVELS[view.level(count)]}`}
          />
        ))}
      </div>
      <p className="sr-only">
        {view.total} analyses, conversations and alerts in the last 12 weeks.
      </p>
      <div aria-hidden className="mt-3 flex items-center justify-end gap-1 text-xs text-dim">
        Less
        {LEVELS.map((l) => (
          <span key={l} className={`size-2.5 rounded-[3px] ${l}`} />
        ))}
        More
      </div>
    </Card>
  );
}

type Item = { id: string; at: string; icon: LucideIcon; title: string; kind: string; href: string; status?: ReactNode };

/** The latest analyses, conversations and alerts, newest first. */
export function RecentActivity({ workspaceId }: { workspaceId: string }) {
  const { data: runs } = useRuns(workspaceId);
  const { data: conversations } = useConversations(workspaceId);
  const { data: alerts } = useAlerts(workspaceId, false);
  const { data: datasets } = useDatasets(workspaceId);
  const base = `/w/${workspaceId}`;
  const items = useMemo(() => {
    const names = new Map((datasets ?? []).map((d) => [d.id, d.name]));
    const list: Item[] = [
      ...(runs ?? []).map((r) => ({
        id: `r${r.id}`,
        at: r.created_at,
        icon: BarChart3,
        title: `Analysis of ${names.get(r.dataset_id) ?? "a dataset"}`,
        kind: "Analysis",
        href: `${base}/runs/${r.id}`,
        status: <StatusLabel run={r.status} />,
      })),
      ...(conversations ?? []).map((c) => ({
        id: `c${c.id}`,
        at: c.updated_at,
        icon: MessagesSquare,
        title: c.title,
        kind: `Conversation about ${names.get(c.dataset_id) ?? "a dataset"}`,
        href: `${base}/ask/${c.id}`,
      })),
      ...(alerts?.items ?? []).map((a) => ({
        id: `a${a.id}`,
        at: a.created_at,
        icon: Bell,
        title: a.title,
        kind: `Alert on ${a.dataset_name}`,
        href: `${base}/alerts`,
      })),
    ];
    return list.sort((a, b) => b.at.localeCompare(a.at)).slice(0, 6);
  }, [runs, conversations, alerts, datasets, base]);

  return (
    <Card title="Recent activity" className="lg:col-span-2">
      {items.length === 0 ? (
        <p className="mt-4 text-sm text-mist">Nothing yet. Run an analysis or ask a question and it shows up here.</p>
      ) : (
        <ul className="mt-3 divide-y divide-line">
          {items.map(({ id, at, icon: Icon, title, kind, href, status }) => (
            <li key={id}>
              <Link href={href} className="group flex items-center gap-4 py-3">
                <span className="grid size-10 shrink-0 place-items-center rounded-xl border border-line bg-raised">
                  <Icon aria-hidden className="size-4" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium group-hover:underline">{title}</span>
                  <span className="block truncate text-sm text-dim">
                    {kind}, {ago(at)}
                  </span>
                </span>
                {status && <span className="hidden shrink-0 sm:block">{status}</span>}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
