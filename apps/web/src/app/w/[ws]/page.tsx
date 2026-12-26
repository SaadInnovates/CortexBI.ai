"use client";

import { StatusLabel } from "@/components/app/status";
import { Upload } from "@/components/app/upload";
import { Embedding } from "@/components/three";
import { Notice, PageHeader, Spinner } from "@/components/ui";
import type { Dataset } from "@/lib/api/client";
import { ago, bytes } from "@/lib/format";
import { useDatasets, useWorkspace } from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import { KIND_LABEL } from "@/lib/sources";
import { Cable } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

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
      <Cable aria-hidden className="size-4 text-signal" />
      Or import from a database or API
    </Link>
  );
}

export default function DataHome() {
  const { ws } = useParams<{ ws: string }>();
  const { data: datasets, isPending, error } = useDatasets(ws);
  const { data: workspace } = useWorkspace(ws);
  const editor = canEdit(workspace?.role);

  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader title="Data" />
      {isPending ? (
        <Spinner label="Loading your data" />
      ) : error ? (
        <Notice>We couldn&rsquo;t load this workspace&rsquo;s data. Refresh to try again.</Notice>
      ) : datasets.length === 0 ? (
        <section className="grid grid-cols-1 items-center gap-8 lg:grid-cols-[minmax(0,42rem)_minmax(0,1fr)]">
          <div className="grid grid-cols-1 gap-6">
          <div>
            <h2 className="text-xl font-semibold">Start with a file</h2>
            <p className="mt-2 text-mist">
              Upload an export from your sales system, billing tool or ad platform. One row per order, invoice or
              day works best. CortexBI profiles it, then you can run an analysis or ask questions.
            </p>
          </div>
          <Upload workspaceId={ws} large />
          {editor && !workspace?.demo_expires_at && <SourcesLink workspaceId={ws} />}
          </div>
          <Embedding className="hidden h-80 lg:block" />
        </section>
      ) : (
        <>
          <div className="grid grid-cols-1 items-center gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
            <div className="grid gap-3">
              <Upload workspaceId={ws} />
              {editor && !workspace?.demo_expires_at && <SourcesLink workspaceId={ws} />}
            </div>
            <Embedding className="hidden h-48 lg:block" />
          </div>
          <section aria-labelledby="files">
            <h2 id="files" className="sr-only">
              Datasets
            </h2>
            <ul className="divide-y divide-line rounded-xl border border-line">
              {datasets.map((dataset) => {
                return (
                  <li key={dataset.id}>
                    <Link
                      href={`/w/${ws}/datasets/${dataset.id}`}
                      className="grid grid-cols-1 gap-1 px-5 py-4 hover:bg-deep sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center sm:gap-6"
                    >
                      <div className="min-w-0">
                        <p className="truncate font-semibold">{dataset.name}</p>
                        <p className="truncate text-sm text-dim">{summary(dataset)}</p>
                      </div>
                      <DatasetStatus dataset={dataset} />
                    </Link>
                  </li>
                );
              })}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
