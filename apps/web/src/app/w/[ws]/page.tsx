"use client";

import { ActivityGrid, RecentActivity, SpendTrend, WeekBars } from "@/components/app/overview";
import { StatusLabel } from "@/components/app/status";
import { Upload } from "@/components/app/upload";
import { Embedding } from "@/components/three";
import { Button, Notice, PageHeader, Spinner, Tile, useFieldId } from "@/components/ui";
import type { Dataset } from "@/lib/api/client";
import { ago, bytes, compact } from "@/lib/format";
import { useConversations, useDashboards, useDatasets, useStartConversation, useWorkspace } from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import { KIND_LABEL } from "@/lib/sources";
import { Cable } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

function summary(dataset: Dataset): string {
  const version = dataset.latest_version;
  if (!version) return `Created ${ago(dataset.created_at)}`;
  const rows = version.row_count !== null ? `, ${version.row_count.toLocaleString("en-US")} rows` : "";
  if (dataset.source) {
    const from = dataset.source.connection_name ?? `a removed ${KIND_LABEL[dataset.source.kind]} source`;
    return `From ${from}: ${dataset.source.description}${rows}, fetched ${ago(version.created_at)}`;
  }
  return `${version.source_filename}, ${bytes(version.size_bytes)}${rows}, uploaded ${ago(dataset.created_at)}`;
}

function DatasetStatus({ dataset }: { dataset: Dataset }) {
  const newer = dataset.newer_version;
  if (newer?.status === "pending" || newer?.status === "ingesting") return <StatusLabel dataset={newer.status} />;
  if (newer?.status === "failed") {
    return (
      <span className="inline-flex items-center gap-2 text-sm text-mist">
        <span className="size-2 rounded-full bg-flare" aria-hidden="true" />
        {dataset.source ? "Last refresh failed" : "Newest upload failed"}
      </span>
    );
  }
  return dataset.latest_version ? <StatusLabel dataset={dataset.latest_version.status} /> : null;
}

function SourcesLink({ workspaceId }: { workspaceId: string }) {
  return (
    <Link
      href={`/w/${workspaceId}/sources`}
      className="inline-flex w-fit items-center gap-2 text-sm text-mist underline-offset-4 hover:text-frost hover:underline"
    >
      <Cable aria-hidden className="size-4 text-frost" />
      Or import from a database or API
    </Link>
  );
}

function source(dataset: Dataset): string {
  if (dataset.source) return dataset.source.connection_name ?? `Removed ${KIND_LABEL[dataset.source.kind]} source`;
  return dataset.latest_version?.source_filename ?? "Upload";
}

/** Start a conversation about one dataset, straight from the overview. */
function AskCard({ workspaceId, datasets }: { workspaceId: string; datasets: Dataset[] }) {
  const router = useRouter();
  const start = useStartConversation(workspaceId);
  const ready = datasets.filter((d) => d.latest_version?.status === "ready");
  const [choice, setChoice] = useState("");
  const selectId = useFieldId("ask-about");
  const datasetId = choice || ready[0]?.id;

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (datasetId) start.mutate(datasetId, { onSuccess: (c) => router.push(`/w/${workspaceId}/ask/${c.id}`) });
  }

  return (
    <section
      aria-labelledby="ask-heading"
      className="relative flex min-h-[20rem] flex-col justify-between gap-8 overflow-hidden rounded-[1.75rem] border border-line bg-deep p-6 shadow-card sm:p-8"
    >
      <Embedding className="pointer-events-none absolute inset-y-0 right-0 hidden w-[55%] grayscale sm:block" />
      <div className="relative max-w-sm">
        <h2 id="ask-heading" className="title text-[clamp(1.75rem,2.6vw,2.25rem)]">
          Ask your data a question.
        </h2>
        <p className="mt-3 text-mist">
          A team of agents writes the SQL, checks the result and shows every query behind the answer.
        </p>
      </div>
      {ready.length > 0 ? (
        <form
          onSubmit={onSubmit}
          className="relative flex w-full max-w-lg flex-wrap items-center gap-2 rounded-[1.75rem] border border-line-strong bg-deep p-1.5 pl-4 sm:flex-nowrap sm:rounded-full"
        >
          <label htmlFor={selectId} className="shrink-0 text-sm text-dim">
            Ask about
          </label>
          <select
            id={selectId}
            value={datasetId}
            onChange={(e) => setChoice(e.target.value)}
            className="min-w-0 flex-1 truncate bg-transparent py-2 text-sm font-medium text-frost focus:outline-none"
          >
            {ready.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
          <Button type="submit" disabled={start.isPending} className="w-full sm:w-auto">
            Start a conversation
          </Button>
        </form>
      ) : (
        <p className="relative text-sm text-mist">You can ask questions once a dataset finishes profiling.</p>
      )}
      {start.isError && (
        <div className="relative">
          <Notice>We couldn&rsquo;t start the conversation. Try again.</Notice>
        </div>
      )}
    </section>
  );
}

export default function DataHome() {
  const { ws } = useParams<{ ws: string }>();
  const { data: datasets, isPending, error } = useDatasets(ws);
  const { data: workspace } = useWorkspace(ws);
  const { data: conversations } = useConversations(ws);
  const { data: dashboards } = useDashboards(ws);
  const editor = canEdit(workspace?.role);
  const canImport = editor && !workspace?.demo_expires_at;

  if (isPending) return <Spinner label="Loading your data" />;
  if (error) return <Notice>We couldn&rsquo;t load this workspace&rsquo;s data. Refresh to try again.</Notice>;

  if (datasets.length === 0) {
    return (
      <div className="grid grid-cols-1 gap-8">
        <PageHeader title="Data" />
        <section className="grid grid-cols-1 items-center gap-8 lg:grid-cols-[minmax(0,42rem)_minmax(0,1fr)]">
          <div className="grid grid-cols-1 gap-6">
            <div>
              <h2 className="title text-[1.75rem]">Start with a file</h2>
              <p className="mt-2 text-mist">
                Upload an export from your sales system, billing tool or ad platform. One row per order, invoice or
                day works best. CortexBI profiles it, then you can run an analysis or ask questions.
              </p>
            </div>
            <Upload workspaceId={ws} large />
            {canImport && <SourcesLink workspaceId={ws} />}
          </div>
          <Embedding className="hidden h-80 grayscale lg:block" />
        </section>
      </div>
    );
  }

  const ready = datasets.filter((d) => d.latest_version?.status === "ready").length;
  const rows = datasets.reduce((sum, d) => sum + (d.latest_version?.row_count ?? 0), 0);
  const lastConversation = conversations?.[0];

  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title="Data"
        description="Your files and imported tables. Open one to run an analysis, or start a conversation about it."
      />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)]">
        <AskCard workspaceId={ws} datasets={datasets} />
        <section
          aria-labelledby="add-heading"
          className="grid content-start gap-5 rounded-[1.75rem] border border-line bg-deep p-6 shadow-card sm:p-8"
        >
          <h2 id="add-heading" className="title text-[1.5rem]">
            Add data
          </h2>
          <Upload workspaceId={ws} />
          {canImport && <SourcesLink workspaceId={ws} />}
        </section>
      </div>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Tile strong label="Datasets" value={datasets.length} detail={`${ready} ready to analyse`} />
        <Tile label="Rows profiled" value={compact(rows)} detail="Across the latest versions" />
        <Tile
          label="Conversations"
          value={conversations?.length ?? "\u2013"}
          detail={lastConversation ? `Last one ${ago(lastConversation.updated_at)}` : "None yet"}
        />
        <Tile label="Dashboards" value={dashboards?.length ?? "\u2013"} detail="Pinned answers and charts" />
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <SpendTrend workspaceId={ws} />
        <WeekBars workspaceId={ws} />
        <RecentActivity workspaceId={ws} />
        <ActivityGrid workspaceId={ws} />
      </div>

      <section aria-labelledby="files" className="overflow-hidden rounded-[1.75rem] border border-line bg-deep shadow-card">
        <div className="flex items-baseline justify-between gap-4 px-6 pt-6 pb-4">
          <h2 id="files" className="title text-[1.5rem]">
            Datasets
          </h2>
          <p className="text-sm text-dim tabular-nums">{datasets.length} in this workspace</p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[44rem] text-left text-sm">
            <thead className="border-y border-line bg-raised/60 text-xs text-dim">
              <tr>
                <th scope="col" className="px-6 py-3 font-medium">Name</th>
                <th scope="col" className="px-4 py-3 font-medium">Source</th>
                <th scope="col" className="px-4 py-3 text-right font-medium">Rows</th>
                <th scope="col" className="px-4 py-3 font-medium">Updated</th>
                <th scope="col" className="px-6 py-3 font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {datasets.map((dataset) => {
                const version = dataset.latest_version;
                return (
                  <tr key={dataset.id} className="group relative transition-colors hover:bg-raised/60">
                    <td className="max-w-[18rem] px-6 py-4">
                      <Link
                        href={`/w/${ws}/datasets/${dataset.id}`}
                        className="block truncate font-medium after:absolute after:inset-0 focus-visible:outline-none group-has-[:focus-visible]:underline"
                        title={summary(dataset)}
                      >
                        {dataset.name}
                      </Link>
                    </td>
                    <td className="max-w-[14rem] truncate px-4 py-4 text-mist">{source(dataset)}</td>
                    <td className="px-4 py-4 text-right text-mist tabular-nums">
                      {version?.row_count != null ? version.row_count.toLocaleString("en-US") : "\u2013"}
                    </td>
                    <td className="px-4 py-4 whitespace-nowrap text-mist">{ago(version?.created_at ?? dataset.created_at)}</td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <DatasetStatus dataset={dataset} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
