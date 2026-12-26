"use client";

import { Button, Notice, PageHeader, Spinner } from "@/components/ui";
import { ago } from "@/lib/format";
import { useCreateDashboard, useDashboards, useWorkspace } from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import { Globe, LayoutGrid } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

function NewDashboard({ workspaceId }: { workspaceId: string }) {
  const router = useRouter();
  const create = useCreateDashboard(workspaceId);
  const [name, setName] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    const dashboard = await create.mutateAsync({ name: name.trim() });
    router.push(`/w/${workspaceId}/dashboards/${dashboard.id}`);
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="Dashboard name"
        aria-label="Dashboard name"
        maxLength={120}
        className="h-10 w-56 rounded-md border border-line-strong bg-deep px-3 text-sm placeholder:text-dim focus:border-signal"
      />
      <Button type="submit" disabled={!name.trim() || create.isPending}>
        {create.isPending ? "Creating" : "New dashboard"}
      </Button>
      {create.error && <Notice>{create.error.message}</Notice>}
    </form>
  );
}

export default function DashboardsPage() {
  const { ws } = useParams<{ ws: string }>();
  const { data: dashboards, isPending, error } = useDashboards(ws);
  const { data: workspace } = useWorkspace(ws);
  const editable = canEdit(workspace?.role);

  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title="Dashboards"
        description="Charts and tables pinned from conversations. Refresh them against new data, or share a read-only link."
      >{editable && <NewDashboard workspaceId={ws} />}</PageHeader>
      {isPending ? (
        <Spinner label="Loading dashboards" />
      ) : error ? (
        <Notice>{error.message}</Notice>
      ) : dashboards.length === 0 ? (
        <section className="grid max-w-xl gap-3 rounded-[1.75rem] border border-line bg-deep p-8 shadow-card">
          <LayoutGrid aria-hidden className="size-6 text-signal" />
          <h2 className="title text-[1.5rem]">Keep the answers that matter</h2>
          <p className="text-mist">
            In a conversation, choose <span className="text-frost">Pin</span> on any chart or table to add it to a
            dashboard. Arrange them, refresh them against new data, and share a read-only link.
          </p>
          <Link href={`/w/${ws}/ask`} className="w-fit text-sm text-signal hover:underline">
            Go to conversations
          </Link>
        </section>
      ) : (
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {dashboards.map((d) => (
            <li key={d.id}>
              <Link
                href={`/w/${ws}/dashboards/${d.id}`}
                className="group grid h-full gap-3 rounded-2xl border border-line bg-deep shadow-card p-5 hover:border-line-strong hover:bg-deep"
              >
                <div className="flex items-start justify-between gap-3">
                  <h2 className="font-semibold group-hover:text-signal">{d.name}</h2>
                  {d.shared && (
                    <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-signal/30 px-2 py-0.5 text-xs text-signal">
                      <Globe aria-hidden className="size-3" />
                      Shared
                    </span>
                  )}
                </div>
                {d.description && <p className="line-clamp-2 text-sm text-mist">{d.description}</p>}
                <p className="mt-auto text-xs text-dim">
                  {d.widget_count} {d.widget_count === 1 ? "widget" : "widgets"}, updated {ago(d.updated_at)}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
