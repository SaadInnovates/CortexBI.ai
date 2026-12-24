"use client";

import { useAddWidget, useCreateDashboard, useDashboards } from "@/lib/queries";
import { Check, Pin, Plus } from "lucide-react";
import Link from "next/link";
import { useRef, useState, type FormEvent } from "react";

export type PinSource = { message_id: number; kind: "chart" | "query"; index: number };

/** Pins one chart or query result from a saved answer to a dashboard (an existing one or a new one). */
export function PinButton({ workspaceId, source }: { workspaceId: string; source: PinSource }) {
  const menu = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [pinned, setPinned] = useState<{ id: string; name: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { data: dashboards } = useDashboards(workspaceId);
  const add = useAddWidget(workspaceId);
  const create = useCreateDashboard(workspaceId);
  const busy = add.isPending || create.isPending;

  async function pinTo(id: string, dashboardName: string) {
    setError(null);
    try {
      await add.mutateAsync({ dashboardId: id, body: { source, size: "half" } });
      setPinned({ id, name: dashboardName });
      if (menu.current) menu.current.open = false;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't pin this.");
    }
  }

  async function createAndPin(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) return;
    try {
      const dashboard = await create.mutateAsync({ name: trimmed });
      setName("");
      await pinTo(dashboard.id, dashboard.name);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't create the dashboard.");
    }
  }

  if (pinned) {
    return (
      <Link
        href={`/w/${workspaceId}/dashboards/${pinned.id}`}
        className="inline-flex items-center gap-1.5 text-sm text-ok hover:underline"
      >
        <Check aria-hidden className="size-3.5" />
        Pinned to {pinned.name}
      </Link>
    );
  }

  return (
    <details ref={menu} className="relative" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-sm text-mist hover:text-frost">
        <Pin aria-hidden className="size-3.5" />
        Pin
      </summary>
      {open && (
        <div className="absolute right-0 z-20 mt-2 w-64 rounded-lg border border-line-strong bg-deep p-1.5 shadow-xl shadow-black/50">
          <p className="px-2 pt-1 pb-1.5 text-xs text-dim">Pin to a dashboard</p>
          <ul className="max-h-48 overflow-y-auto">
            {(dashboards ?? []).map((d) => (
              <li key={d.id}>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => pinTo(d.id, d.name)}
                  className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-sm text-mist hover:bg-raised hover:text-frost disabled:opacity-50"
                >
                  <span className="truncate">{d.name}</span>
                  <span className="shrink-0 text-xs text-dim">{d.widget_count}</span>
                </button>
              </li>
            ))}
          </ul>
          <form onSubmit={createAndPin} className="mt-1 flex items-center gap-1 border-t border-line pt-1.5">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="New dashboard name"
              aria-label="New dashboard name"
              maxLength={120}
              className="min-w-0 flex-1 rounded-md bg-raised px-2 py-1.5 text-sm placeholder:text-dim"
            />
            <button
              type="submit"
              disabled={busy || !name.trim()}
              aria-label="Create dashboard and pin"
              className="rounded-md p-1.5 text-signal hover:bg-raised disabled:text-dim"
            >
              <Plus aria-hidden className="size-4" />
            </button>
          </form>
          {error && (
            <p role="alert" className="px-2 pt-1.5 text-xs text-danger">
              {error}
            </p>
          )}
        </div>
      )}
    </details>
  );
}
