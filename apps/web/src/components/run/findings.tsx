"use client";

import { DataTable, ForecastChart } from "@/components/charts/charts";
import { formatValue, signedPct } from "@/lib/format";
import type { AnalysisResult } from "@/lib/types";
import { useState, type ReactNode } from "react";

const title = (metric: string) => metric.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const monthYear = (iso: string) =>
  new Date(iso).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });

function Section({ id, heading, intro, children }: { id: string; heading: string; intro?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="grid grid-cols-1 gap-5 border-t border-line pt-8">
      <div>
        <h2 id={id} className="text-xl font-semibold tracking-tight">
          {heading}
        </h2>
        {intro && <p className="mt-1 max-w-3xl text-mist">{intro}</p>}
      </div>
      {children}
    </section>
  );
}

function KeyFigures({ result }: { result: AnalysisResult }) {
  return (
    <Section id="figures" heading="Key figures">
      <dl className="figures grid grid-cols-2 gap-x-8 gap-y-6 sm:grid-cols-3 lg:grid-cols-4">
        {result.kpis
          .filter((kpi, i, all) => all.findIndex((k) => k.label === kpi.label) === i)
          .map((kpi) => (
          <div key={kpi.id}>
            <dt className="text-sm text-mist">{kpi.label}</dt>
            <dd className="mt-1 text-2xl font-semibold tracking-tight">{formatValue(kpi.value, kpi.unit)}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

function TrendsAndForecasts({ result }: { result: AnalysisResult }) {
  const metrics = result.trends.map((t) => t.metric);
  const [metric, setMetric] = useState(metrics[0]);
  const trend = result.trends.find((t) => t.metric === metric);
  const forecast = result.forecasts.find((f) => f.metric === metric);
  if (!trend) return null;

  return (
    <Section
      id="trends"
      heading="Trends and forecast"
      intro="Each measure over time, with the next periods forecast and the range they will most likely fall in."
    >
      {metrics.length > 1 && (
        <div role="tablist" aria-label="Measure" className="flex flex-wrap gap-2">
          {metrics.map((m) => (
            <button
              key={m}
              type="button"
              role="tab"
              aria-selected={m === metric}
              onClick={() => setMetric(m)}
              className={`rounded-md border px-3 py-1.5 text-sm ${
                m === metric ? "border-signal text-frost" : "border-line-strong text-mist hover:text-frost"
              }`}
            >
              {title(m)}
            </button>
          ))}
        </div>
      )}
      <div role="tabpanel" className="grid grid-cols-1 gap-4 rounded-xl border border-line bg-deep p-5">
        <p>
          {title(trend.metric)} moved {signedPct(trend.total_change_pct)} over the period
          {trend.significant ? ", a steady trend rather than noise." : ", but the movement isn't a reliable trend."}
          {forecast?.backtest_mape !== null && forecast?.backtest_mape !== undefined && (
            <span className="text-mist">
              {" "}
              On past data, forecasts like this were off by {forecast.backtest_mape.toFixed(0)}% on average.
            </span>
          )}
        </p>
        <ForecastChart metric={title(trend.metric)} points={trend.points} forecast={forecast?.horizon ?? []} />
      </div>
    </Section>
  );
}

function WhatChanged({ result }: { result: AnalysisResult }) {
  if (!result.period_comparisons.length) return null;
  return (
    <Section id="changes" heading="What changed" intro="The latest full period against the one before, and what drove the difference.">
      <div className="grid grid-cols-1 gap-6">
        {result.period_comparisons.map((comparison) => {
          const explanation = result.change_explanations.find((e) => e.metric === comparison.metric);
          return (
            <div key={comparison.metric} className="grid grid-cols-1 gap-3">
              <p>
                <span className="font-semibold">{title(comparison.metric)}</span>:{" "}
                {formatValue(comparison.current_value)} in {monthYear(comparison.current_period)}, against{" "}
                {formatValue(comparison.previous_value)} in {monthYear(comparison.previous_period)}
                {comparison.delta_pct !== null && ` (${signedPct(comparison.delta_pct)})`}.
                {explanation &&
                  ` Splitting by ${explanation.dimension} explains ${(explanation.explained_share * 100).toFixed(0)}% of the change.`}
              </p>
              {explanation && (
                <DataTable
                  caption={`${title(comparison.metric)} change by ${explanation.dimension}`}
                  columns={[title(explanation.dimension), "Before", "After", "Change", "Share of change"]}
                  rows={explanation.contributors.map((c) => ({
                    [title(explanation.dimension)]: c.value,
                    Before: formatValue(c.previous),
                    After: formatValue(c.current),
                    Change: formatValue(c.delta),
                    "Share of change": `${(c.share_of_change * 100).toFixed(1)}%`,
                  }))}
                />
              )}
            </div>
          );
        })}
      </div>
    </Section>
  );
}

function Unusual({ result }: { result: AnalysisResult }) {
  const anomalies = result.anomalies;
  if (!anomalies) return null;
  const columns = anomalies.rows[0] ? Object.keys(anomalies.rows[0].values) : [];
  return (
    <Section
      id="unusual"
      heading="Unusual records"
      intro={
        anomalies.anomaly_count
          ? `${anomalies.anomaly_count.toLocaleString("en-US")} of ${anomalies.row_count.toLocaleString("en-US")} records (${(anomalies.anomaly_rate * 100).toFixed(1)}%) don't fit the pattern of similar records. Check them before relying on totals.`
          : "No records stand out from the pattern of similar records."
      }
    >
      {anomalies.rows.length > 0 && (
        <div className="border-l-2 border-flare pl-4">
          <DataTable
            caption="Unusual records and why they stand out"
            columns={["Why it stands out", ...columns]}
            rows={anomalies.rows.slice(0, 50).map((row) => ({
              "Why it stands out": row.contributions
                .slice(0, 2)
                .map((c) => `${c.feature} far from usual`)
                .join("; "),
              ...row.values,
            }))}
          />
        </div>
      )}
    </Section>
  );
}

function Exposure({ result }: { result: AnalysisResult }) {
  const drivers = result.drivers?.drivers ?? [];
  if (!result.concentration.length && !drivers.length) return null;
  return (
    <Section id="exposure" heading="Concentration and drivers">
      <div className="grid grid-cols-1 gap-8 md:grid-cols-2">
        {result.concentration.length > 0 && (
          <div className="grid grid-cols-1 gap-3">
            <h3 className="font-semibold">Where revenue concentrates</h3>
            <ul className="grid grid-cols-1 gap-2 text-mist">
              {result.concentration.map((c) => (
                <li key={`${c.dimension}-${c.metric}`}>
                  <span className="text-frost">{c.top_category}</span> accounts for {(c.top_share * 100).toFixed(1)}% of{" "}
                  {c.metric} by {c.dimension}
                  {c.risk === "high" ? ", a high concentration." : "."}
                </li>
              ))}
            </ul>
          </div>
        )}
        {drivers.length > 0 && result.drivers && (
          <div className="grid grid-cols-1 gap-3">
            <h3 className="font-semibold">What moves with {result.drivers.outcome}</h3>
            <ul className="grid grid-cols-1 gap-2 text-mist">
              {drivers.map((d) => (
                <li key={d.metric}>
                  <span className="text-frost">{title(d.metric)}</span>: {d.strength} association (r ={" "}
                  {d.correlation.toFixed(2)}, likely between {d.ci_low.toFixed(2)} and {d.ci_high.toFixed(2)})
                </li>
              ))}
            </ul>
            <p className="text-sm text-dim">{result.drivers.note}</p>
          </div>
        )}
      </div>
    </Section>
  );
}

export function Findings({ result }: { result: AnalysisResult }) {
  return (
    <div className="grid grid-cols-1 gap-10">
      <KeyFigures result={result} />
      <TrendsAndForecasts result={result} />
      <WhatChanged result={result} />
      <Unusual result={result} />
      <Exposure result={result} />
    </div>
  );
}
