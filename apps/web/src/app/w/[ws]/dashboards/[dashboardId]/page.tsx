"use client";

import { WidgetView } from "@/components/dashboards/widget-view";
import { Button, Notice, Spinner } from "@/components/ui";
import type { DashboardDetail, Widget } from "@/lib/api/client";
import { ago } from "@/lib/format";
import {
  useAddWidget,
  useDashboard,
  useDeleteDashboard,
  useDeleteWidget,
  useRefreshDashboard,
  useSetLayout,
  useShareDashboard,
  useUnshareDashboard,
  useUpdateDashboard,
  useUpdateWidget,
  useWorkspace,
} from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import {
  ArrowDown,
  ArrowUp,
  Check,
  Copy,
  Globe,
  Maximize2,
  Minimize2,
  Pencil,
  RefreshCw,
  StickyNote,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";

function IconButton({
  label,
  onClick,
  disabled,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className="rounded p-1.5 text-dim hover:bg-raised hover:text-frost disabled:opacity-30 disabled:hover:bg-transparent"
    >
      {children}
    </button>
  );
}

function WidgetCard({
  workspaceId,
  dashboardId,
  widget,
  editable,
  first,
  last,
  onMove,
}: {
  workspaceId: string;
  dashboardId: string;
  widget: Widget;
  editable: boolean;
  first: boolean;
  last: boolean;
  onMove: (direction: -1 | 1) => void;
}) {
  const update = useUpdateWidget(workspaceId, dashboardId);
  const remove = useDeleteWidget(workspaceId, dashboardId);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(widget.title);
  const [text, setText] = useState(String((widget.spec as { text?: string }).text ?? ""));

  function save(event: FormEvent) {
    event.preventDefault();
    const body: { title?: string; text?: string } = {};
    if (title.trim() && title.trim() !== widget.title) body.title = title.trim();
    if (widget.kind === "note" && text.trim()) body.text = text.trim();
    update.mutate({ widgetId: widget.id, body }, { onSuccess: () => setEditing(false) });
  }

  return (
    <article
      className={`grid min-w-0 grid-rows-[auto_1fr_auto] gap-3 rounded-2xl border border-line bg-deep shadow-card p-5 ${
        widget.size === "full" ? "lg:col-span-2" : ""
      }`}
    >
      <header className="flex items-start justify-between gap-3">
        {editing ? (
          <form onSubmit={save} className="grid w-full gap-2">
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              aria-label="Widget title"
              maxLength={200}
              autoFocus
              className="rounded-md border border-line-strong bg-abyss px-2 py-1.5 font-semibold"
            />
            {widget.kind === "note" && (
              <textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                aria-label="Note text"
                maxLength={4000}
                rows={4}
                className="rounded-md border border-line-strong bg-abyss px-2 py-1.5 text-sm"
              />
            )}
            <div className="flex gap-2">
              <Button type="submit" className="h-8 px-3" disabled={update.isPending}>
                Save
              </Button>
              <Button type="button" tone="quiet" className="h-8 px-3" onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </div>
          </form>
        ) : (
          <h2 className="min-w-0 font-semibold">{widget.title}</h2>
        )}
        {editable && !editing && (
          <div className="-mt-1 -mr-1.5 flex shrink-0 items-center">
            <IconButton label="Move earlier" onClick={() => onMove(-1)} disabled={first}>
              <ArrowUp aria-hidden className="size-4" />
            </IconButton>
            <IconButton label="Move later" onClick={() => onMove(1)} disabled={last}>
              <ArrowDown aria-hidden className="size-4" />
            </IconButton>
            <IconButton
              label={widget.size === "full" ? "Make half width" : "Make full width"}
              onClick={() =>
                update.mutate({ widgetId: widget.id, body: { size: widget.size === "full" ? "half" : "full" } })
              }
            >
              {widget.size === "full" ? (
                <Minimize2 aria-hidden className="size-4" />
              ) : (
                <Maximize2 aria-hidden className="size-4" />
              )}
            </IconButton>
            <IconButton label="Edit" onClick={() => setEditing(true)}>
              <Pencil aria-hidden className="size-4" />
            </IconButton>
            <IconButton
              label="Remove from dashboard"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(`Remove “${widget.title}” from this dashboard?`)) remove.mutate(widget.id);
              }}
            >
              <Trash2 aria-hidden className="size-4" />
            </IconButton>
          </div>
        )}
      </header>
      <div className="min-w-0">
        <WidgetView widget={widget} />
      </div>
      {widget.refreshed_at && <p className="text-xs text-dim">Data as of {ago(widget.refreshed_at)}</p>}
    </article>
  );
}

function ShareDialog({
  workspaceId,
  dashboard,
  open,
  onClose,
}: {
  workspaceId: string;
  dashboard: DashboardDetail;
  open: boolean;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const share = useShareDashboard(workspaceId, dashboard.id);
  const unshare = useUnshareDashboard(workspaceId, dashboard.id);
  const [url, setUrl] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const el = dialog.current;
    if (open && el && !el.open) el.showModal();
    if (!open && el?.open) el.close();
  }, [open]);

  async function createLink() {
    const result = await share.mutateAsync();
    setUrl(`${window.location.origin}${result.path}`);
    setCopied(false);
  }

  async function copy() {
    if (!url) return;
    await navigator.clipboard.writeText(url);
    setCopied(true);
  }

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="share-title"
      className="m-auto w-[min(32rem,calc(100vw-2rem))] rounded-xl border border-line-strong bg-deep p-6 text-frost shadow-2xl shadow-black/60 backdrop:bg-abyss/70 backdrop:backdrop-blur-sm"
    >
      <h2 id="share-title" className="text-lg font-semibold">
        Share “{dashboard.name}”
      </h2>
      <p className="mt-2 text-sm text-mist">
        Anyone with the link can view this dashboard without signing in. They see the charts, tables and notes, not
        the SQL behind them or anything else in this workspace.
      </p>

      {url ? (
        <div className="mt-5 grid gap-2">
          <div className="flex items-center gap-2 rounded-md border border-line-strong bg-abyss p-1 pl-3">
            <input
              readOnly
              value={url}
              aria-label="Share link"
              onFocus={(e) => e.target.select()}
              className="min-w-0 flex-1 bg-transparent font-mono text-xs text-mist"
            />
            <Button type="button" className="h-8 px-3" onClick={copy}>
              {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
          <p className="text-xs text-dim">This is the only time the link is shown. Copy it now.</p>
        </div>
      ) : dashboard.shared ? (
        <Notice tone="info">
          A link is active. You can replace it with a new one (the old link stops working) or turn sharing off.
        </Notice>
      ) : null}

      {(share.error || unshare.error) && (
        <div className="mt-3">
          <Notice>{(share.error ?? unshare.error)?.message}</Notice>
        </div>
      )}

      <div className="mt-6 flex flex-wrap justify-between gap-3">
        {dashboard.shared ? (
          <Button
            type="button"
            tone="danger"
            disabled={unshare.isPending}
            onClick={() => unshare.mutate(undefined, { onSuccess: () => setUrl(null) })}
          >
            Turn off sharing
          </Button>
        ) : (
          <span />
        )}
        <div className="flex gap-2">
          <Button type="button" tone="quiet" onClick={onClose}>
            Done
          </Button>
          <Button type="button" onClick={createLink} disabled={share.isPending}>
            {share.isPending ? "Creating link" : dashboard.shared ? "Create new link" : "Create link"}
          </Button>
        </div>
      </div>
    </dialog>
  );
}

function Title({ workspaceId, dashboard, editable }: { workspaceId: string; dashboard: DashboardDetail; editable: boolean }) {
  const update = useUpdateDashboard(workspaceId, dashboard.id);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(dashboard.name);
  const [description, setDescription] = useState(dashboard.description ?? "");

  if (!editing) {
    return (
      <div className="min-w-0">
        <h1 className="display flex items-center gap-2 text-[clamp(2rem,4vw,2.75rem)]">
          {dashboard.name}
          {editable && (
            <button
              type="button"
              aria-label="Rename dashboard"
              onClick={() => setEditing(true)}
              className="rounded p-1 text-dim hover:bg-raised hover:text-frost"
            >
              <Pencil aria-hidden className="size-4" />
            </button>
          )}
        </h1>
        {dashboard.description && <p className="mt-1 max-w-prose text-mist">{dashboard.description}</p>}
      </div>
    );
  }
  return (
    <form
      className="grid w-full max-w-xl gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        update.mutate(
          { name: name.trim() || dashboard.name, description: description.trim() || null },
          { onSuccess: () => setEditing(false) },
        );
      }}
    >
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        aria-label="Dashboard name"
        maxLength={120}
        autoFocus
        className="rounded-md border border-line-strong bg-deep px-3 py-2 text-xl font-semibold"
      />
      <input
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        aria-label="Description"
        placeholder="What is this dashboard for? (optional)"
        maxLength={2000}
        className="rounded-md border border-line-strong bg-deep px-3 py-2 text-sm placeholder:text-dim"
      />
      <div className="flex gap-2">
        <Button type="submit" className="h-8 px-3" disabled={update.isPending}>
          Save
        </Button>
        <Button type="button" tone="quiet" className="h-8 px-3" onClick={() => setEditing(false)}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export default function DashboardPage() {
  const { ws, dashboardId } = useParams<{ ws: string; dashboardId: string }>();
  const router = useRouter();
  const { data: dashboard, isPending, error } = useDashboard(ws, dashboardId);
  const { data: workspace } = useWorkspace(ws);
  const editable = canEdit(workspace?.role);
  const admin = workspace?.role === "owner" || workspace?.role === "admin";
  const layout = useSetLayout(ws, dashboardId);
  const refresh = useRefreshDashboard(ws, dashboardId);
  const addNote = useAddWidget(ws);
  const remove = useDeleteDashboard(ws);
  const [sharing, setSharing] = useState(false);

  if (isPending) return <Spinner label="Loading dashboard" />;
  if (error) return <Notice>{error.message}</Notice>;

  const widgets = dashboard.widgets;

  function move(index: number, direction: -1 | 1) {
    const ids = widgets.map((w) => w.id);
    const target = index + direction;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    layout.mutate(ids);
  }

  return (
    <div className="grid grid-cols-1 gap-8">
      <nav aria-label="Breadcrumb" className="-mb-4 text-sm text-dim">
        <Link href={`/w/${ws}/dashboards`} className="hover:text-frost">
          Dashboards
        </Link>
      </nav>
      <header className="flex flex-wrap items-start justify-between gap-4 border-b border-line pb-6">
        <Title key={`${dashboard.name}|${dashboard.description}`} workspaceId={ws} dashboard={dashboard} editable={editable} />
        <div className="flex flex-wrap items-center gap-2">
          {editable && (
            <>
              <Button
                tone="quiet"
                disabled={addNote.isPending}
                onClick={() =>
                  addNote.mutate({ dashboardId, body: { text: "Write a note for readers of this dashboard.", size: "half" } })
                }
              >
                <StickyNote aria-hidden className="size-4" />
                Add note
              </Button>
              <Button tone="quiet" disabled={refresh.isPending || widgets.length === 0} onClick={() => refresh.mutate()}>
                <RefreshCw aria-hidden className={`size-4 ${refresh.isPending ? "animate-spin" : ""}`} />
                {refresh.isPending ? "Refreshing" : "Refresh data"}
              </Button>
            </>
          )}
          {admin && (
            <Button onClick={() => setSharing(true)}>
              <Globe aria-hidden className="size-4" />
              {dashboard.shared ? "Shared" : "Share"}
            </Button>
          )}
        </div>
      </header>

      {refresh.data && (
        <Notice tone={refresh.data.failed.length ? "danger" : "info"}>
          {refresh.data.failed.length
            ? `Refreshed ${refresh.data.refreshed}. Couldn't refresh: ${refresh.data.failed.join(", ")}. Their data may have changed shape; pin a new version from a conversation.`
            : `Refreshed ${refresh.data.refreshed} ${refresh.data.refreshed === 1 ? "widget" : "widgets"} against the latest data.`}
        </Notice>
      )}

      {widgets.length === 0 ? (
        <section className="grid max-w-xl gap-2 rounded-[1.75rem] border border-line bg-deep p-8 shadow-card">
          <h2 className="font-semibold">Nothing pinned yet</h2>
          <p className="text-mist">
            Open a conversation and choose <span className="text-frost">Pin</span> on a chart or table to add it here.
          </p>
          <Link href={`/w/${ws}/ask`} className="w-fit text-sm text-signal hover:underline">
            Go to conversations
          </Link>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {widgets.map((widget, i) => (
            <WidgetCard
              key={widget.id}
              workspaceId={ws}
              dashboardId={dashboardId}
              widget={widget}
              editable={editable}
              first={i === 0}
              last={i === widgets.length - 1}
              onMove={(direction) => move(i, direction)}
            />
          ))}
        </div>
      )}

      {editable && (
        <div className="border-t border-line pt-6">
          <Button
            tone="danger"
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm(`Delete “${dashboard.name}”? Its widgets and share link go too.`)) {
                remove.mutate(dashboard.id, { onSuccess: () => router.replace(`/w/${ws}/dashboards`) });
              }
            }}
          >
            <Trash2 aria-hidden className="size-4" />
            Delete dashboard
          </Button>
        </div>
      )}

      {admin && (
        <ShareDialog workspaceId={ws} dashboard={dashboard} open={sharing} onClose={() => setSharing(false)} />
      )}
    </div>
  );
}
