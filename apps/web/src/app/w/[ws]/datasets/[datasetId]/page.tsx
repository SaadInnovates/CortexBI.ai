"use client";

import { DataTable } from "@/components/charts/charts";
import { StatusLabel } from "@/components/app/status";
import { DotColumns, type Bar } from "@/components/three";
import { Button, Notice, PageHeader, Spinner } from "@/components/ui";
import { ago, bytes } from "@/lib/format";
import { ScheduleControl } from "@/components/alerts/schedule-control";
import { useDataset, usePreview, useRuns, useStartConversation, useStartRun, useWorkspace } from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

type Column = { name: string; type: string; null_ratio: number; distinct_count: number; sample_values?: unknown[] };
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
  const editor = canEdit(workspace?.role);

  if (isPending) return <Spinner label="Loading the dataset" />;
  if (error || !dataset) return <Notice>We couldn&rsquo;t find this dataset. It may have been deleted.</Notice>;

  const profile = version?.profile as { columns?: Column[] } | null | undefined;
  const model = version?.semantic_model as Semantic | null | undefined;
  const actionError = startRun.error?.message ?? ask.error?.message;

  return (
    <div className="grid grid-cols-1 gap-10">
      <PageHeader title={dataset.name}>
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
          <span>{version.source_filename}</span>
          <span>{bytes(version.size_bytes)}</span>
          {version.row_count !== null && <span>{version.row_count.toLocaleString("en-US")} rows</span>}
          {version.column_count !== null && <span>{version.column_count} columns</span>}
          <span>Uploaded {ago(version.created_at)}</span>
        </section>
      )}

      {version?.status === "failed" && (
        <Notice>
          We couldn&rsquo;t read this file{version.error ? `: ${version.error}` : "."} Check that it has a header row
          and one record per row, then upload it again.
        </Notice>
      )}
      {(version?.status === "pending" || version?.status === "ingesting") && (
        <Spinner label="Reading the file and profiling each column. This usually takes a few seconds." />
      )}

      {ready && (
        <>
          <section aria-labelledby="analyses" className="grid grid-cols-1 gap-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="analyses" className="text-lg font-semibold">
                Analyses
              </h2>
              <ScheduleControl workspaceId={ws} datasetId={datasetId} editable={editor} />
            </div>
            {runs && runs.length > 0 ? (
              <ul className="divide-y divide-line rounded-xl border border-line">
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

          {profile?.columns && (
            <section aria-labelledby="columns" className="grid grid-cols-1 gap-4">
              <h2 id="columns" className="text-lg font-semibold">
                Columns
              </h2>
              <figure className="grid gap-1">
                <DotColumns className="h-48 sm:h-56" bars={columnBars(profile.columns, model)} />
                <figcaption className="text-xs text-dim">
                  Each bar is a column, as tall as its number of distinct values. Cyan bars are measures and time,
                  violet bars are categories, grey bars are identifiers and other columns.
                </figcaption>
              </figure>
              <DataTable
                caption="Columns, their detected type and role"
                columns={["Column", "Type", "Role", "Missing", "Distinct values"]}
                rows={profile.columns.map((c) => ({
                  Column: c.name,
                  Type: c.type,
                  Role: roleOf(c.name, model),
                  Missing: `${(c.null_ratio * 100).toFixed(1)}%`,
                  "Distinct values": c.distinct_count,
                }))}
              />
            </section>
          )}

          {preview && (
            <section aria-labelledby="preview" className="grid grid-cols-1 gap-4">
              <h2 id="preview" className="text-lg font-semibold">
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
