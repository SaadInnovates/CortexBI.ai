"use client";

import { StatusLabel } from "@/components/app/status";
import { Upload } from "@/components/app/upload";
import { Embedding } from "@/components/three";
import { Notice, PageHeader, Spinner } from "@/components/ui";
import { ago, bytes } from "@/lib/format";
import { useDatasets } from "@/lib/queries";
import Link from "next/link";
import { useParams } from "next/navigation";

export default function DataHome() {
  const { ws } = useParams<{ ws: string }>();
  const { data: datasets, isPending, error } = useDatasets(ws);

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
          </div>
          <Embedding className="hidden h-80 lg:block" />
        </section>
      ) : (
        <>
          <div className="grid grid-cols-1 items-center gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
            <Upload workspaceId={ws} />
            <Embedding className="hidden h-48 lg:block" />
          </div>
          <section aria-labelledby="files">
            <h2 id="files" className="sr-only">
              Uploaded files
            </h2>
            <ul className="divide-y divide-line rounded-xl border border-line">
              {datasets.map((dataset) => {
                const version = dataset.latest_version;
                return (
                  <li key={dataset.id}>
                    <Link
                      href={`/w/${ws}/datasets/${dataset.id}`}
                      className="grid grid-cols-1 gap-1 px-5 py-4 hover:bg-deep sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center sm:gap-6"
                    >
                      <div className="min-w-0">
                        <p className="truncate font-semibold">{dataset.name}</p>
                        <p className="truncate text-sm text-dim">
                          {version
                            ? `${version.source_filename}, ${bytes(version.size_bytes)}${
                                version.row_count !== null ? `, ${version.row_count.toLocaleString("en-US")} rows` : ""
                              }, uploaded ${ago(dataset.created_at)}`
                            : `Created ${ago(dataset.created_at)}`}
                        </p>
                      </div>
                      {version && <StatusLabel dataset={version.status} />}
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
