"use client";

import { StatusLabel } from "@/components/app/status";
import { Findings } from "@/components/run/findings";
import { NarrativeView } from "@/components/run/narrative";
import { Progress, STAGE_COUNT, stageOf } from "@/components/run/progress";
import { Flow, TrendScan } from "@/components/three";
import { EmailReport, ReportActions } from "@/components/run/report";
import { ReviewPanel } from "@/components/run/review";
import { Notice, PageHeader, Spinner } from "@/components/ui";
import { ago } from "@/lib/format";
import { useDataset, useRun, useWorkspace } from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import type { AnalysisResult } from "@/lib/types";
import { useRunEvents } from "@/lib/use-run-events";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function RunPage() {
  const { ws, runId } = useParams<{ ws: string; runId: string }>();
  const { data: run, isPending, error } = useRun(ws, runId);
  const { data: dataset } = useDataset(ws, run?.dataset_id ?? "");
  const { data: workspace } = useWorkspace(ws);
  const active = run?.status === "queued" || run?.status === "running";
  const { events, connectionLost } = useRunEvents(ws, runId, active);
  const [emailing, setEmailing] = useState(false);

  if (isPending) return <Spinner label="Loading the analysis" />;
  if (error || !run) return <Notice>We couldn&rsquo;t find this analysis.</Notice>;

  const result = run.result as AnalysisResult | null;
  const headline = result?.trends.find((t) => t.points.length > 2);
  const usage = run.llm_usage as { calls?: number; cost_usd?: number; model?: string | null };

  return (
    <div className="grid grid-cols-1 gap-10">
      <div className="grid grid-cols-1 gap-2">
        {dataset && (
          <Link href={`/w/${ws}/datasets/${run.dataset_id}`} className="w-fit text-sm text-mist hover:text-frost">
            {dataset.name}
          </Link>
        )}
        <PageHeader title="Analysis">
          <StatusLabel run={run.status} />
          <span className="text-sm text-dim">Started {ago(run.created_at)}</span>
          {run.status === "succeeded" && (
            <ReportActions
              workspaceId={ws}
              runId={runId}
              emailing={emailing}
              onEmail={workspace?.demo_expires_at ? undefined : () => setEmailing((v) => !v)}
            />
          )}
        </PageHeader>
      </div>

      {emailing && run.status === "succeeded" && (
        <EmailReport workspaceId={ws} runId={runId} onClose={() => setEmailing(false)} />
      )}

      {active && (
        <section aria-labelledby="progress" className="grid grid-cols-1 items-center gap-8 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
          <div className="grid grid-cols-1 gap-5">
            <h2 id="progress" className="text-lg font-semibold">
              {run.status === "queued" ? "Waiting for a worker" : "Working on it"}
            </h2>
            <Progress events={events} />
            {connectionLost && (
              <Notice tone="info">Lost the live connection. Reconnecting; the analysis keeps running meanwhile.</Notice>
            )}
          </div>
          <Flow
            className="h-56 sm:h-72"
            total={STAGE_COUNT}
            reached={Math.max(stageOf(events).index, 0)}
            done={stageOf(events).done}
          />
        </section>
      )}

      {run.status === "failed" && (
        <Notice>
          The analysis failed{run.error ? `: ${run.error}` : "."} Check the dataset&rsquo;s columns, then run it again.
        </Notice>
      )}

      {run.status === "awaiting_review" && (
        <ReviewPanel workspaceId={ws} runId={runId} reason={run.review_reason} canReview={canEdit(workspace?.role)} />
      )}

      {result && !active && (
        <>
          {headline && (
            <figure className="grid gap-1">
              <TrendScan
                key={headline.metric}
                className="h-48 sm:h-60"
                actual={headline.points.map((p) => p.value)}
                forecast={
                  result.forecasts
                    .find((f) => f.metric === headline.metric)
                    ?.horizon.map((h) => ({ value: h.value, lower: h.lower_80, upper: h.upper_80 })) ?? []
                }
              />
              <figcaption className="text-xs text-dim">
                {headline.metric.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase())} by{" "}
                {headline.grain === "month" ? "month" : headline.grain}, with the forecast continuing in a fainter line and its likely range as a cloud of points.
                The exact figures are in the chart below.
              </figcaption>
            </figure>
          )}
          {result.narrative && <NarrativeView narrative={result.narrative} facts={result.facts} />}
          <Findings result={result} />
          {usage.calls ? (
            <p className="text-sm text-dim">
              AI cost for this analysis: ${(usage.cost_usd ?? 0).toFixed(4)} across {usage.calls} model{" "}
              {usage.calls === 1 ? "call" : "calls"}
              {usage.model ? ` (${usage.model})` : ""}.
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}
