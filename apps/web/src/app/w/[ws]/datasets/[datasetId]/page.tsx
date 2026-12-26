"use client";

import { DataTable } from "@/components/charts/charts";
import { StatusLabel } from "@/components/app/status";
import { DotColumns, type Bar } from "@/components/three";
import { Button, Notice, PageHeader, Spinner } from "@/components/ui";
import { ago, bytes, sentence } from "@/lib/format";
import { ScheduleControl } from "@/components/alerts/schedule-control";
import { ColumnRoles, type ProfileColumn } from "@/components/datasets/column-roles";
import type { SemanticModel } from "@/lib/api/client";
import {
  useDataset,
  usePreview,
  useRefreshDataset,
  useRuns,
  useStartConversation,
  useStartRun,
  useWorkspace,
} from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import { KIND_LABEL } from "@/lib/sources";
import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

type Column = ProfileColumn;
type Semantic = {
  time_column?: string | null;
  entity_column?: string | null;
  metrics?: { column: string; aggregation: string }[];
  dimensions?: string[];
  identifier_columns?: string[];
};

function roleOf(column: string, model: Semantic | null | undefined): string {
  if (!model) return "";
  if (model.time_column === column) return "Time";
  if (model.entity_column === column) return "Customer";
  const metric = model.metrics?.find((m) => m.column === column);
  if (metric) return `Measure (${metric.aggregation})`;
  if (model.dimensions?.includes(column)) return "Category";
  if (model.identifier_columns?.includes(column)) return "Identifier";
  return "";
}

function columnBars(columns: Column[], model: Semantic | null | undefined): Bar[] {
  const most = Math.max(...columns.map((c) => c.distinct_count), 1);
  return columns.map((c) => {
    const role = roleOf(c.name, model);
    return {
      value: Math.log10(c.distinct_count + 1) / Math.log10(most + 1),
      tone: role === "Time" || role.startsWith("Measure") ? "signal" : role === "Category" || role === "Customer" ? "agent" : "dim",
    };
  });
}

export default function DatasetPage() {
  const { ws, datasetId } = useParams<{ ws: string; datasetId: string }>();
  const router = useRouter();
  const { data: workspace } = useWorkspace(ws);
  const { data: dataset, isPending, error } = useDataset(ws, datasetId);
  const version = dataset?.latest_version;
  const ready = version?.status === "ready";
  const { data: preview } = usePreview(ws, datasetId, ready ? version?.id : undefined);
  const { data: runs } = useRuns(ws, datasetId);
  const startRun = useStartRun(ws);
  const ask = useStartConversation(ws);
  const refresh = useRefreshDataset(ws, datasetId);
  const editor = canEdit(workspace?.role);

  if (isPending) return <Spinner label="Loading the dataset" />;
  if (error || !dataset) return <Notice>We couldn&rsquo;t find this dataset. It may have been deleted.</Notice>;

  const profile = version?.profile as { columns?: Column[] } | null | undefined;
  const model = version?.semantic_model as Semantic | null | undefined;
  const actionError = startRun.error?.message ?? ask.error?.message ?? refresh.error?.message;
  const source = dataset.source;
  const newer = dataset.newer_version;
  const refreshing = newer?.status === "pending" || newer?.status === "ingesting";
  const sourceName = source ? (source.connection_name ?? `a removed ${KIND_LABEL[source.kind]} source`) : "";
  const orphaned = Boolean(source && !source.connection_id);
  const refreshBlocked = !editor
    ? "Viewers can't refresh data."
    : orphaned
      ? "Its data source was removed, so it can't be refreshed."
      : undefined;

  return (
    <div className="grid grid-cols-1 gap-10">
      <PageHeader title={dataset.name}>
        {source && (
          <Button
            tone="quiet"
            disabled={Boolean(refreshBlocked) || refresh.isPending || refreshing}
            title={refreshBlocked}
            onClick={() => refresh.mutate()}
          >
            <RefreshCw aria-hidden className={`size-4 ${refreshing ? "motion-safe:animate-spin" : ""}`} />
            {refreshing ? "Refreshing" : "Refresh data"}
          </Button>
        )}
        {ready && (
          <>
            <Button
              tone="quiet"
              disabled={!editor || ask.isPending}
              title={editor ? undefined : "Viewers can read conversations but not start them."}
              onClick={() =>
                ask.mutate(datasetId, { onSuccess: (c) => router.push(`/w/${ws}/ask/${c.id}`) })
              }
            >
              Ask a question
            </Button>
            <Button
              disabled={!editor || startRun.isPending}
              title={editor ? undefined : "Viewers can read analyses but not run them."}
              onClick={() =>
                startRun.mutate(datasetId, { onSuccess: (run) => router.push(`/w/${ws}/runs/${run.id}`) })
              }
            >
              {startRun.isPending ? "Starting analysis" : "Run analysis"}
            </Button>
          </>
        )}
      </PageHeader>

      {actionError && <Notice>{actionError}</Notice>}

      {version && (
        <section className="flex flex-wrap items-center gap-x-8 gap-y-2 text-sm text-mist">
          <StatusLabel dataset={version.status} />
          <span>{source ? `From ${sourceName}: ${source.description}` : version.source_filename}</span>
          <span>{bytes(version.size_bytes)}</span>
          {version.row_count !== null && <span>{version.row_count.toLocaleString("en-US")} rows</span>}
          {version.column_count !== null && <span>{version.column_count} columns</span>}
          <span>
            {source ? "Fetched" : "Uploaded"} {ago(version.created_at)}
          </span>
        </section>
      )}

      {refreshing && (
        <Spinner
          label={
            source
              ? `Fetching the latest rows from ${sourceName}. The current data stays in use until they're ready.`
              : "Reading the new upload. The current version stays in use until it's ready."
          }
        />
      )}
      {orphaned && version?.status === "ready" && (
        <Notice tone="info">
          The data source this dataset came from was removed, so it can&rsquo;t be refreshed. Its{" "}
          {version.row_count !== null ? `${version.row_count.toLocaleString("en-US")} rows` : "data"} stay available
          for analyses and questions.
        </Notice>
      )}
      {newer?.status === "failed" && version && !orphaned && (
        <Notice tone="warning">
          {source
            ? `Couldn't refresh the data: ${sentence(newer.error ?? "the source didn't answer")} Analyses keep using the ${
                version.row_count !== null ? `${version.row_count.toLocaleString("en-US")} rows` : "data"
              } fetched ${ago(version.created_at)}.`
            : `Couldn't read the newest upload, ${newer.source_filename}: ${sentence(newer.error ?? "the file is unreadable")} Analyses keep using version ${version.version}.`}
        </Notice>
      )}
      {version?.status === "failed" &&
        (source ? (
          <Notice>
            We couldn&rsquo;t import the data{version.error ? `: ${sentence(version.error)}` : "."} Fix the problem in the source or
            on the Data sources page, then choose Refresh data.
          </Notice>
        ) : (
          <Notice>
            We couldn&rsquo;t read this file{version.error ? `: ${sentence(version.error)}` : "."} Check that it has a header row
            and one record per row, then upload it again.
          </Notice>
        ))}
      {(version?.status === "pending" || version?.status === "ingesting") && (
        <Spinner
          label={
            source
              ? `Fetching the data from ${sourceName} and profiling each column.`
              : "Reading the file and profiling each column. This usually takes a few seconds."
          }
        />
      )}

      {ready && (
        <>
          <section aria-labelledby="analyses" className="grid grid-cols-1 gap-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="analyses" className="title text-[1.75rem]">
                Analyses
              </h2>
              <ScheduleControl
                workspaceId={ws}
                datasetId={datasetId}
                editable={editor}
                emails={!workspace?.demo_expires_at}
              />
            </div>
            {runs && runs.length > 0 ? (
              <ul className="divide-y divide-line rounded-2xl border border-line bg-deep shadow-card">
                {runs.map((run) => (
                  <li key={run.id}>
                    <Link
                      href={`/w/${ws}/runs/${run.id}`}
                      className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 hover:bg-deep"
                    >
                      <span>Analysis started {ago(run.created_at)}</span>
                      <StatusLabel run={run.status} />
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-mist">
                No analyses yet. Run one to get trends, forecasts, unusual records and a written summary.
              </p>
            )}
          </section>

          {profile?.columns && version && (
            <ColumnRoles
              key={version.id}
              workspaceId={ws}
              datasetId={datasetId}
              columns={profile.columns}
              saved={version.semantic_model as SemanticModel | null}
              confirmedAt={version.semantic_confirmed_at}
              editable={editor}
              running={startRun.isPending}
              onRunAnalysis={() =>
                startRun.mutate(datasetId, { onSuccess: (run) => router.push(`/w/${ws}/runs/${run.id}`) })
              }
            >
              <figure className="grid gap-1">
                <DotColumns className="h-48 sm:h-56" bars={columnBars(profile.columns, model)} />
                <figcaption className="text-xs text-dim">
                  Each bar is a column, as tall as its number of distinct values. Orange bars are measures and time,
                  violet bars are categories, grey bars are identifiers and other columns.
                </figcaption>
              </figure>
            </ColumnRoles>
          )}

          {preview && (
            <section aria-labelledby="preview" className="grid grid-cols-1 gap-4">
              <h2 id="preview" className="title text-[1.75rem]">
                First rows
              </h2>
              <DataTable caption="First rows of the dataset" columns={preview.columns} rows={preview.rows} />
            </section>
          )}
        </>
      )}
    </div>
  );
}
