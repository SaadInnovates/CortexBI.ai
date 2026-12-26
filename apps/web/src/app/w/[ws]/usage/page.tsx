"use client";

import { EChart, type EChartsOption } from "@/components/charts/echart";
import { INK, SERIES } from "@/components/charts/theme";
import { agentLabel, money, seconds } from "@/components/chat/trace";
import { Button, Notice, PageHeader, Spinner } from "@/components/ui";
import { type AiUsage, type UsageBreakdown } from "@/lib/api/client";
import { useAiUsage, useUpdateWorkspace, useWorkspace } from "@/lib/queries";
import { useParams } from "next/navigation";
import { useMemo, useState, type FormEvent } from "react";

const RANGES = [7, 30, 90] as const;
const count = (n: number) => n.toLocaleString("en-US");
const compact = (n: number) => Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);

function BudgetMeter({ usage }: { usage: AiUsage }) {
  const spent = usage.month_to_date_usd;
  const budget = usage.budget_usd;
  const pct = usage.budget_used_pct ?? 0;
  const tone = pct >= 100 ? "bg-danger" : pct >= 80 ? "bg-flare" : "bg-signal";
  const month = new Date().toLocaleString("en-US", { month: "long" });
  return (
    <section aria-labelledby="month" className="rounded-2xl border border-line bg-deep shadow-card p-6">
      <h2 id="month" className="text-sm text-mist">
        Spent in {month}
      </h2>
      <p className="display mt-2 text-[3.5rem] tabular-nums">{money(spent)}</p>
      {budget != null ? (
        <>
          <div
            className="mt-5 h-2 overflow-hidden rounded-full bg-raised"
            role="meter"
            aria-valuemin={0}
            aria-valuemax={budget}
            aria-valuenow={spent}
            aria-label="Monthly AI budget used"
          >
            <div className={`h-full rounded-full ${tone}`} style={{ width: `${Math.min(pct, 100)}%` }} />
          </div>
          <p className="mt-2 text-sm text-mist">
            {pct >= 100 ? (
              <span className="text-danger">Budget reached. New questions and analyses are paused until next month or a higher limit.</span>
            ) : (
              <>
                {pct}% of the {money(budget)} monthly budget, {money(Math.max(budget - spent, 0))} left
              </>
            )}
          </p>
        </>
      ) : (
        <p className="mt-3 text-sm text-dim">No monthly limit is set.</p>
      )}
    </section>
  );
}

function Stat({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="px-5 py-4">
      <dt className="text-sm text-mist">{label}</dt>
      <dd className="title mt-1 text-[1.75rem] tabular-nums">{value}</dd>
      {detail && <dd className="text-xs text-dim">{detail}</dd>}
    </div>
  );
}

function DailyChart({ usage }: { usage: AiUsage }) {
  const option = useMemo<EChartsOption>(() => {
    const days = usage.daily.map((d) => new Date(`${d.date}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" }));
    const bar = { type: "bar", stack: "cost", barMaxWidth: 18, itemStyle: { borderColor: INK.surface, borderWidth: 1 } };
    return {
      grid: { left: 8, right: 8, top: 36, bottom: 4, containLabel: true },
      legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: INK.muted } },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow", shadowStyle: { color: INK.raised } },
        backgroundColor: INK.raised,
        borderColor: INK.border,
        textStyle: { color: INK.text, fontSize: 12 },
        valueFormatter: (v: unknown) => money(Number(v)),
      },
      xAxis: {
        type: "category",
        data: days,
        axisLine: { lineStyle: { color: INK.grid } },
        axisTick: { show: false },
        axisLabel: { color: INK.dim, hideOverlap: true },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: INK.grid } },
        axisLabel: { color: INK.dim, formatter: (v: number) => money(v) },
      },
      series: [
        { ...bar, name: "Questions", data: usage.daily.map((d) => d.chat_cost_usd), itemStyle: { ...bar.itemStyle, color: SERIES[0] } },
        {
          ...bar,
          name: "Column roles",
          data: usage.daily.map((d) => d.other_cost_usd ?? 0),
          itemStyle: { ...bar.itemStyle, color: SERIES[1] },
        },
        {
          ...bar,
          name: "Analysis summaries",
          data: usage.daily.map((d) => d.analysis_cost_usd),
          itemStyle: { ...bar.itemStyle, color: SERIES[2], borderRadius: [4, 4, 0, 0] },
        },
      ],
    };
  }, [usage]);
  return <EChart option={option} height={260} label={`AI spend per day over the last ${usage.days} days`} />;
}

function Breakdown({ title, rows, label }: { title: string; rows: UsageBreakdown[]; label: (name: string) => string }) {
  const max = Math.max(...rows.map((r) => r.cost_usd), 0);
  const total = rows.reduce((sum, r) => sum + r.cost_usd, 0);
  return (
    <section aria-label={title} className="overflow-hidden rounded-2xl border border-line bg-deep shadow-card">
      <h2 className="border-b border-line bg-deep px-5 py-3 text-sm font-semibold">{title}</h2>
      {rows.length === 0 ? (
        <p className="px-5 py-6 text-sm text-dim">No AI calls in this period.</p>
      ) : (
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-dim">
            <tr className="border-b border-line">
              <th scope="col" className="px-5 py-2 font-normal">Name</th>
              <th scope="col" className="px-3 py-2 text-right font-normal">Calls</th>
              <th scope="col" className="hidden px-3 py-2 text-right font-normal sm:table-cell">Tokens in / out</th>
              <th scope="col" className="hidden px-3 py-2 text-right font-normal md:table-cell">Avg time</th>
              <th scope="col" className="px-5 py-2 text-right font-normal">Cost</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((row) => (
              <tr key={row.name} className="hover:bg-deep">
                <td className="w-full max-w-0 min-w-40 px-5 py-2.5">
                  <p className="truncate" title={label(row.name)}>{label(row.name)}</p>
                  <div className="mt-1.5 h-1 rounded-full bg-raised" aria-hidden>
                    <div className="h-full rounded-full bg-signal/70" style={{ width: `${max ? (row.cost_usd / max) * 100 : 0}%` }} />
                  </div>
                </td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-mist">{count(row.calls)}</td>
                <td className="hidden whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-mist sm:table-cell">
                  {compact(row.input_tokens)} / {compact(row.output_tokens)}
                </td>
                <td className="hidden whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-mist md:table-cell">
                  {row.duration_ms ? seconds(Math.round(row.duration_ms / row.calls)) : "–"}
                </td>
                <td className="whitespace-nowrap px-5 py-2.5 text-right tabular-nums">
                  {money(row.cost_usd)}
                  <span className="block text-xs text-dim">{total ? Math.round((row.cost_usd / total) * 100) : 0}%</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function BudgetForm({ workspaceId, current }: { workspaceId: string; current: number | null }) {
  const update = useUpdateWorkspace(workspaceId);
  const [value, setValue] = useState(current != null ? String(current) : "");
  const [saved, setSaved] = useState(false);

  function submit(event: FormEvent) {
    event.preventDefault();
    setSaved(false);
    const amount = value.trim() === "" ? null : Number(value);
    update.mutate({ ai_monthly_budget_usd: amount }, { onSuccess: () => setSaved(true) });
  }

  return (
    <form onSubmit={submit} className="rounded-2xl border border-line bg-deep shadow-card p-5">
      <h2 className="text-sm font-semibold">Monthly AI budget</h2>
      <p className="mt-1 max-w-prose text-sm text-mist">
        When this month&rsquo;s spend reaches the limit, new questions and analyses are paused until the next month.
        Leave it empty for no limit.
      </p>
      <div className="mt-4 flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">
          <span className="text-mist">Limit in USD</span>
          <span className="flex items-center rounded-md border border-line-strong bg-deep focus-within:border-signal">
            <span className="pl-3 text-dim">$</span>
            <input
              type="number"
              inputMode="decimal"
              min={0}
              step="0.01"
              value={value}
              onChange={(event) => {
                setValue(event.target.value);
                setSaved(false);
              }}
              placeholder="No limit"
              className="w-32 bg-transparent px-2 py-2 tabular-nums outline-none"
            />
          </span>
        </label>
        <Button type="submit" disabled={update.isPending}>
          {update.isPending ? "Saving" : "Save budget"}
        </Button>
        {saved && <p role="status" className="py-2 text-sm text-ok">Budget saved.</p>}
      </div>
      {update.error && (
        <div className="mt-3">
          <Notice>{update.error.message}</Notice>
        </div>
      )}
    </form>
  );
}

export default function UsagePage() {
  const { ws } = useParams<{ ws: string }>();
  const [days, setDays] = useState<number>(30);
  const { data: usage, isPending, error } = useAiUsage(ws, days);
  const { data: workspace } = useWorkspace(ws);
  const canManage = workspace?.role === "owner" || workspace?.role === "admin";

  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader title="AI usage" description="What the AI agents cost this workspace, by day, by agent and by model.">
        <div role="group" aria-label="Period" className="flex rounded-lg border border-line p-0.5">
          {RANGES.map((range) => (
            <button
              key={range}
              type="button"
              aria-pressed={days === range}
              onClick={() => setDays(range)}
              className={`rounded-md px-3 py-1.5 text-sm ${days === range ? "bg-raised text-frost" : "text-mist hover:text-frost"}`}
            >
              {range} days
            </button>
          ))}
        </div>
      </PageHeader>

      {isPending ? (
        <Spinner label="Loading AI usage" />
      ) : error ? (
        <Notice>{error.message}</Notice>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
            <BudgetMeter usage={usage} />
            <dl className="grid grid-cols-2 divide-line rounded-2xl border border-line bg-deep shadow-card sm:grid-cols-4 sm:divide-x [&>div:nth-child(n+3)]:border-t [&>div:nth-child(n+3)]:border-line sm:[&>div:nth-child(n+3)]:border-t-0">
              <Stat label={`Last ${usage.days} days`} value={money(usage.totals.cost_usd)} />
              <Stat label="Model calls" value={count(usage.totals.calls)} />
              <Stat
                label="Tokens"
                value={compact(usage.totals.input_tokens + usage.totals.output_tokens)}
                detail={`${compact(usage.totals.input_tokens)} in, ${compact(usage.totals.output_tokens)} out`}
              />
              <Stat
                label="Work done"
                value={count(usage.totals.answers + usage.totals.analyses)}
                detail={`${count(usage.totals.answers)} answers, ${count(usage.totals.analyses)} summaries`}
              />
            </dl>
          </div>

          <section aria-labelledby="daily" className="rounded-2xl border border-line bg-deep shadow-card p-5">
            <h2 id="daily" className="mb-3 text-sm font-semibold">
              Spend per day
            </h2>
            <DailyChart usage={usage} />
          </section>

          <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
            <Breakdown title="By agent" rows={usage.by_agent} label={agentLabel} />
            <Breakdown title="By model" rows={usage.by_model} label={(name) => name} />
          </div>

          {canManage ? (
            <BudgetForm key={String(usage.budget_usd)} workspaceId={ws} current={usage.budget_usd} />
          ) : (
            <p className="text-sm text-dim">Only owners and admins can change the monthly budget.</p>
          )}
        </>
      )}
    </div>
  );
}
