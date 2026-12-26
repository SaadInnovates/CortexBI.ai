"use client";

import { ConnectionForm } from "@/components/sources/connection-form";
import { Button, Notice, PageHeader, Spinner } from "@/components/ui";
import type { Connection } from "@/lib/api/client";
import { ago } from "@/lib/format";
import { useCheckConnection, useConnections, useDeleteConnection, useWorkspace } from "@/lib/queries";
import { canAdmin, canEdit } from "@/lib/roles";
import { KIND_LABEL, describeConfig } from "@/lib/sources";
import { Braces, CircleAlert, CircleCheck, Database, Leaf, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

const ICON: Record<Connection["kind"], LucideIcon> = { postgres: Database, mongodb: Leaf, rest: Braces };

function health(connection: Connection): { ok: boolean | null; text: string } {
  if (connection.last_error) return { ok: false, text: `Last check failed: ${connection.last_error}` };
  if (connection.last_checked_at) return { ok: true, text: `Working, last used ${ago(connection.last_checked_at)}` };
  return { ok: null, text: "Not tested yet" };
}

function ConnectionRow({ connection, workspaceId, admin }: { connection: Connection; workspaceId: string; admin: boolean }) {
  const router = useRouter();
  const check = useCheckConnection(workspaceId);
  const remove = useDeleteConnection(workspaceId);
  const [editing, setEditing] = useState(false);
  const Icon = ICON[connection.kind];
  const state = health(connection);
  const used =
    connection.dataset_count === 0
      ? "No datasets yet"
      : `Used by ${connection.dataset_count} ${connection.dataset_count === 1 ? "dataset" : "datasets"}`;

  if (editing) {
    return (
      <li>
        <ConnectionForm workspaceId={workspaceId} connection={connection} onDone={() => setEditing(false)} onCancel={() => setEditing(false)} />
      </li>
    );
  }

  function confirmRemove() {
    const count = connection.dataset_count;
    const kept =
      count === 0
        ? ""
        : count === 1
          ? " The dataset imported from it keeps its data, but can't be refreshed."
          : ` The ${count} datasets imported from it keep their data, but can't be refreshed.`;
    if (window.confirm(`Remove ${connection.name}?${kept}`)) remove.mutate(connection.id);
  }

  return (
    <li className="grid gap-3 rounded-2xl border border-line bg-deep shadow-card px-5 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-signal" />
          <div className="min-w-0">
            <h3 className="font-medium text-frost">{connection.name}</h3>
            <p className="truncate text-sm text-mist">
              {KIND_LABEL[connection.kind]} at {describeConfig(connection.config)}
            </p>
            <p className="text-xs text-dim">{used}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button className="h-8 px-3" onClick={() => router.push(`/w/${workspaceId}/sources/${connection.id}`)}>
            Import data
          </Button>
          <Button tone="quiet" className="h-8 px-3" onClick={() => check.mutate(connection.id)} disabled={check.isPending}>
            {check.isPending ? "Connecting" : "Test"}
          </Button>
          {admin && (
            <>
              <Button tone="quiet" className="h-8 px-3" onClick={() => setEditing(true)}>
                Edit
              </Button>
              <Button tone="danger" className="h-8 px-3" disabled={remove.isPending} onClick={confirmRemove}>
                Remove
              </Button>
            </>
          )}
        </div>
      </div>
      <p
        role="status"
        className={`flex items-start gap-2 text-sm ${state.ok === false ? "text-danger" : state.ok ? "text-mist" : "text-dim"}`}
      >
        {state.ok === false ? (
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
        ) : state.ok ? (
          <CircleCheck aria-hidden className="mt-0.5 size-4 shrink-0 text-ok" />
        ) : null}
        <span>{check.data?.ok ? check.data.message : state.text}</span>
      </p>
      {(check.error ?? remove.error) && <Notice>{(check.error ?? remove.error)?.message}</Notice>}
    </li>
  );
}

export default function SourcesPage() {
  const { ws } = useParams<{ ws: string }>();
  const router = useRouter();
  const { data: workspace } = useWorkspace(ws);
  const editor = canEdit(workspace?.role);
  const admin = canAdmin(workspace?.role);
  const { data: connections, isPending, error } = useConnections(ws, editor);
  const [adding, setAdding] = useState(false);
  const openImport = (saved: Connection) => router.push(`/w/${ws}/sources/${saved.id}`);

  if (workspace && !editor) {
    return (
      <div className="grid gap-6">
        <PageHeader title="Data sources" />
        <Notice tone="info">Editors and admins can import data from databases and APIs. Ask an admin for access.</Notice>
      </div>
    );
  }

  const empty = connections?.length === 0;
  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title="Data sources"
        description={
          <>
            Connect a database or API once, then import tables from it as datasets. CortexBI only reads. Refresh an
            imported dataset when you need the latest rows, or schedule its analysis and it refreshes first.
          </>
        }
      >
        {admin && !empty && !adding && <Button onClick={() => setAdding(true)}>Add a data source</Button>}
      </PageHeader>

      {isPending || !workspace ? (
        <Spinner label="Loading data sources" />
      ) : error ? (
        <Notice>We couldn&rsquo;t load the data sources. Refresh to try again.</Notice>
      ) : (
        <>
          {(adding || (empty && admin)) && (
            <ConnectionForm workspaceId={ws} onDone={openImport} onCancel={empty ? undefined : () => setAdding(false)} />
          )}
          {empty && !admin && (
            <Notice tone="info">No data sources yet. An admin can add one here, then you can import from it.</Notice>
          )}
          {!empty && (
            <ul className="grid gap-3">
              {connections.map((c) => (
                <ConnectionRow key={c.id} connection={c} workspaceId={ws} admin={admin} />
              ))}
            </ul>
          )}
          <p className="text-sm text-dim">
            Have a file instead?{" "}
            <Link href={`/w/${ws}`} className="text-signal underline underline-offset-4">
              Upload it on the Data page
            </Link>
          </p>
        </>
      )}
    </div>
  );
}
